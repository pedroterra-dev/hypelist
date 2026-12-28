import hashlib
import os
import re
from servicos.historico import juntar
from flask.sessions import SecureCookieSessionInterface
from datetime import datetime, timedelta, timezone
from itertools import groupby, zip_longest
from servicos.descricoes import CANCELADOS, DESCRICOES
from servicos.steam import em_portugues
from servicos.traducao import traduzir_jogo

from dotenv import load_dotenv
load_dotenv()

from flask import Flask, Response, abort, g, render_template, request, url_for

from servicos.noticias import (ANIME_FEEDS, FEEDS, TEMAS_ANIME, buscar_animes, buscar_noticia,
                      buscar_noticias, noticias_do_jogo, tempo_relativo)
from markupsafe import Markup
from servicos.ofertas import brl, buscar_ofertas_todas
from servicos.rawg import PLATAFORMAS, RawgIndisponivel, calendario_completo, detalhe, home as dados_home, jogos_da_plataforma, procurar

app = Flask(__name__)
_chave = os.environ.get("SECRET_KEY")
if not _chave:
    raise RuntimeError("Defina SECRET_KEY no .env (local) ou nas variáveis de ambiente (hospedagem).")
app.secret_key = _chave
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")



def _endereco_do_site():
    """Endereço público, usado no sitemap, no canonical e nas imagens de compartilhamento."""
    definido = os.environ.get("SITE_URL", "").strip().rstrip("/")
    if os.environ.get("VERCEL") and (not definido or "localhost" in definido):
        # na Vercel, sem SITE_URL válida: usa o domínio de produção, que ela mesma informa
        return "https://" + os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "myhypelist.vercel.app")
    return definido or "http://localhost:5000"


SITE_URL = _endereco_do_site()
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
         "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]

# Coloque em "link" o endereço da loja (ou seu link de afiliado)
GIFTCARDS = [
    {"nome": "Steam", "valores": [20, 50, 100], "link": ""},
    {"nome": "PlayStation", "valores": [60, 100, 250], "link": ""},
    {"nome": "Xbox", "valores": [50, 100, 200], "link": ""},
]


def dias(n):
    """Filtro: 0 -> 'hoje', 1 -> 'amanhã', 5 -> 'em 5 dias'."""
    if n is None:
        return ""
    if n < 0:
        return "já saiu"
    if n == 0:
        return "hoje"
    return "amanhã" if n == 1 else f"em {n} dias"


CORES_LOJA = {"Steam": "steam", "Epic Games": "epic", "PlayStation": "playstation",
              "Xbox": "xbox", "Nintendo": "nintendo"}


@app.template_filter("classe_loja")
def classe_loja(loja):
    """Classe de CSS com a cor da loja (ver .loja-* no style.css)."""
    return "loja-" + CORES_LOJA.get(loja, "outra")


@app.template_filter("extenso")
def extenso(d):
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


@app.template_filter("mes_curto")
def mes_curto(d):
    return MESES[d.month - 1][:3]


app.jinja_env.filters["tempo"] = tempo_relativo
app.jinja_env.filters["dias"] = dias
app.jinja_env.filters["brl"] = brl


@app.template_global()
def abrir(n):
    """Atributos do link de uma notícia: página própria do Hypelist (se tiver id) ou o site de origem."""
    if n.get("id"):
        return Markup('href="%s"') % url_for("noticia", id_noticia=n["id"])
    return Markup('href="%s" target="_blank" rel="noopener noreferrer"') % n["link"]


@app.template_filter("leve")
def imagem_leve(url, largura):
    """Pede uma versão menor da imagem aos servidores que oferecem isso (os outros ficam iguais)."""
    url = url or ""
    if "futurecdn.net/" in url:            # PC Gamer, GamesRadar e Tom's Hardware mandam em 1920px
        return re.sub(r"-(\d{3,4})-(\d{2})\.(\w+)$",
                      lambda m: f"-{min(largura, int(m[1]))}-{m[2]}.{m[3]}", url)
    if "animenewsnetwork.com/thumbnails/crop" in url and "/cms/" in url:
        # a versão de compartilhamento já vem cortada; esta é a imagem inteira
        return re.sub(r"/thumbnails/crop[^/]+/", "/thumbnails/max1000x1500/", url, count=1)
    if "steamstatic.com/" in url and largura <= 650:       # imagens da galeria
        return url.replace(".1920x1080.", ".600x338.")
    if "media.rawg.io/media/" in url:
        largura = 640 if largura <= 650 else 1280          # tamanhos que a RAWG aceita
        return re.sub(r"/media/(games|screenshots)/", rf"/media/resize/{largura}/-/\1/", url, count=1)
    return url


@app.template_global()
def estatico(nome):
    """Arquivo de static/ com um código no endereço que muda junto com o conteúdo (evita cache velho)."""
    with open(os.path.join(app.static_folder, nome), "rb") as arquivo:
        return url_for("static", filename=nome, v=hashlib.md5(arquivo.read()).hexdigest()[:8])


@app.context_processor
def injetar_noticias():
        return {"ticker": buscar_noticias()[:8], "fontes": FEEDS, "fontes_anime": ANIME_FEEDS,
            "giftcards_ativo": any(c["link"] for c in GIFTCARDS),
            "site_url": SITE_URL,
            "contato": os.environ.get("CONTATO_EMAIL", "").strip()}

# ---------- cache na CDN da Vercel ----------
# Só páginas iguais para todo mundo: ofertas fica de fora.
PAGINAS_CACHEAVEIS = {"inicio", "noticias", "noticia", "calendario", "animes", "plataforma", "giftcards", "privacidade", "sobre", "oferta", "jogo", "busca"}


@app.after_request
def cache_na_cdn(resp):
    if (request.method == "GET" and resp.status_code == 200
            and request.endpoint in PAGINAS_CACHEAVEIS
            and "session" not in request.cookies):
        # a página do jogo muda pouco e é a mais cara (RAWG + DeepL): fica 1 hora (ver jogo())
        tempo = g.get("tempo_cdn", 300)
        resp.headers["Cache-Control"] = f"public, max-age=0, s-maxage={tempo}, stale-while-revalidate=3600"
    return resp


class SessaoParaCDN(SecureCookieSessionInterface):
    """O Flask marca 'Vary: Cookie' sempre que a página lê a sessão (mensagens flash),
    e a CDN da Vercel não guarda respostas assim. Nas páginas cacheáveis, tiramos a marca."""
    def save_session(self, app, session, response):
        super().save_session(app, session, response)
        if "s-maxage" in response.headers.get("Cache-Control", ""):
            response.vary.discard("Cookie")


app.session_interface = SessaoParaCDN()

# ---------- páginas ----------

@app.route("/")
def inicio():
    geral, mes, plataformas = dados_home()

    # notícias: manchete (a mais nova com imagem), 2 laterais e o resto no fim da página
    todas = buscar_noticias()
    manchete = next((n for n in todas if n["imagem"]), todas[0] if todas else None)
    laterais = [n for n in todas if n is not manchete][:2]
    usadas = {n["link"] for n in laterais}
    if manchete:
        usadas.add(manchete["link"])
    mais_noticias = [n for n in todas if n["link"] not in usadas][:6]

    # ofertas: grátis, melhor oferta e as seguintes (sem repetir)
    lista_ofertas = buscar_ofertas_todas()
    gratis = next((o for o in lista_ofertas if o.get("gratis")), None)
    pagas = [o for o in lista_ofertas if not o.get("gratis")]
    melhor = pagas[0] if pagas else None
    ofertas_destaque = _intercalar(pagas[1:])[:4]   # alterna as lojas

    # lançamentos: o mais próximo vai para a faixa "Hoje"; a lista de 30 dias não o repete
    futuros = sorted({j["id"]: j for j in geral + mes if j["faltam"] >= 0}.values(),
                     key=lambda j: j["faltam"])
    proximo = futuros[0] if futuros else None
    em_breve = [j for j in mes if j["faltam"] >= 0 and (not proximo or j["id"] != proximo["id"])][:8]

    return render_template(
        "index.html",
        manchete=manchete, laterais=laterais, mais_noticias=mais_noticias,
        proximo=proximo, melhor=melhor, gratis=gratis, ofertas=ofertas_destaque,
        em_breve=em_breve, plataformas=plataformas,
    )


# endereço -> (nome no menu, nome na RAWG)
MENU_PLATAFORMAS = {"pc": ("PC", "PC"), "ps5": ("PS5", "PlayStation"),
                    "xbox": ("Xbox", "Xbox"), "switch": ("Nintendo Switch", "Nintendo Switch")}


@app.route("/plataforma/<slug>")
def plataforma(slug):
    if slug not in MENU_PLATAFORMAS:
        abort(404)
    titulo, nome = MENU_PLATAFORMAS[slug]
    chave = "Nintendo" if slug == "switch" else nome
    noticias = [n for n in buscar_noticias(limite=None) if chave in n["plataformas"].split()][:6]
    return render_template("plataforma.html", titulo=titulo, noticias=noticias,
                           jogos=jogos_da_plataforma(PLATAFORMAS[nome]))


GENEROS = {"Action": "Ação", "Adventure": "Aventura", "RPG": "RPG", "Shooter": "Tiro",
           "Strategy": "Estratégia", "Puzzle": "Quebra-cabeça", "Racing": "Corrida",
           "Sports": "Esportes", "Simulation": "Simulação", "Platformer": "Plataforma",
           "Fighting": "Luta", "Family": "Família", "Casual": "Casual", "Indie": "Indie",
           "Arcade": "Arcade", "Massively Multiplayer": "Multijogador massivo",
           "Educational": "Educacional", "Board Games": "Jogos de tabuleiro", "Card": "Cartas"}


@app.route("/jogo/<int:id_jogo>")
def jogo(id_jogo):
    j = detalhe(id_jogo)
    if not j:
        abort(404)
    j = dict(j)
    da_steam = j["steam"].get("descricao", "")
    j["cancelado"] = CANCELADOS.get(id_jogo, "")
    if j["cancelado"]:
        j["data"] = j["faltam"] = None
    if id_jogo in DESCRICOES:
        j["descricao"], j["origem"] = DESCRICOES[id_jogo], "propria"
    elif em_portugues(da_steam):             # texto oficial em português: dispensa o DeepL
        j["descricao"], j["origem"] = da_steam, "steam"
    else:
        fonte = "RAWG" if j["descricao"] else "Steam"
        j["descricao"], traduzida = traduzir_jogo(id_jogo, j["descricao"] or da_steam)
        j["origem"] = "traduzida" if traduzida else "ingles"
        j["fonte"] = fonte
    # descrição ainda em inglês: guarda por pouco tempo, para a tradução aparecer logo
    g.tempo_cdn = 300 if j["descricao"] and j["origem"] == "ingles" else 3600
    j["generos"] = [GENEROS.get(g, g) for g in j["generos"]]

    # dados estruturados (JSON-LD) para o Google entender a página
    ld = {"@context": "https://schema.org", "@type": "VideoGame", "name": j["nome"],
          "url": f"{SITE_URL}{url_for('jogo', id_jogo=id_jogo)}", "inLanguage": "pt-BR"}
    if j["descricao"]:
        ld["description"] = j["descricao"][:300]
    if j["imagem"]:
        ld["image"] = j["imagem"]
    if j["data"]:
        ld["datePublished"] = j["data"].isoformat()
    if j["generos"]:
        ld["genre"] = j["generos"]
    if j["plataformas"]:
        ld["gamePlatform"] = j["plataformas"]
    if j["devs"]:
        ld["author"] = [{"@type": "Organization", "name": d} for d in j["devs"]]
    if j["publishers"]:
        ld["publisher"] = [{"@type": "Organization", "name": p} for p in j["publishers"]]
    return render_template("jogo.html", j=j, ld=ld, noticias=noticias_do_jogo(j["nome"]))


@app.route("/noticias")
def noticias():
    return render_template("noticias.html", noticias=buscar_noticias())

@app.route("/noticia/<id_noticia>")
def noticia(id_noticia):
    n = buscar_noticia(id_noticia)
    if not n:
        abort(404)
    relacionadas = [x for x in (buscar_animes() if n["categoria"] == "Anime" else buscar_noticias())
                    if x["id"] != n["id"] and x["categoria"] == n["categoria"]][:3]
    return render_template("noticia.html", n=n, relacionadas=relacionadas)

@app.route("/animes")
def animes():
    return render_template("animes.html", noticias=buscar_animes(), temas=list(TEMAS_ANIME))

FILTROS = [("", "Todos"), ("pc", "PC"), ("playstation", "PlayStation"),
           ("xbox", "Xbox"), ("nintendo", "Nintendo")]


@app.route("/calendario")
def calendario():
    plat = request.args.get("plataforma", "")
    q = request.args.get("q", "").strip()
    jogos = calendario_completo()
    if plat in {s for s, _ in FILTROS if s}:
        jogos = [j for j in jogos if plat in j["parents"]]
    if q:
        jogos = [j for j in jogos if q.lower() in j["nome"].lower()]
    meses = [(f"{MESES[m - 1].capitalize()} de {a}", list(g))
             for (a, m), g in groupby(jogos, key=lambda j: (j["data"].year, j["data"].month))]
    return render_template("calendario.html", meses=meses, filtros=FILTROS,
                           plataforma=plat, q=q)


@app.route("/busca")
def busca():
    q = " ".join(request.args.get("q", "").split())[:60]
    jogos, ofertas_achadas, noticias_achadas, rawg_ok = [], [], [], True
    if len(q) >= 2:
        termo = q.lower()
        achados, rawg_ok = procurar(q)
        # os que ainda vão sair (calendário) vêm primeiro: a RAWG costuma deixá-los no fim
        proximos = [j for j in calendario_completo() if termo in j["nome"].lower()]
        ids = {j["id"] for j in proximos}
        jogos = (proximos + [j for j in achados if j["id"] not in ids])[:12]
        ofertas_achadas = [o for o in buscar_ofertas_todas() if termo in o["nome"].lower()][:8]
        noticias_achadas = [n for n in buscar_noticias() + buscar_animes()
                            if termo in (n["titulo"] + " " + n["resumo"]).lower()][:6]
    return render_template("busca.html", q=q, jogos=jogos, ofertas=ofertas_achadas,
                           noticias=noticias_achadas, rawg_ok=rawg_ok)


POR_PAGINA = 48
LOJAS_OFERTAS = ["Steam", "Epic Games", "PlayStation", "Xbox", "Nintendo"]
ORDENS = {"desc": lambda o: -o["desconto"], "menor": lambda o: o["por_brl"],
          "maior": lambda o: -o["por_brl"]}


def _intercalar(ofertas):
    """Alterna as lojas, para os consoles não ficarem no fim da lista."""
    grupos = {}
    for o in ofertas:
        grupos.setdefault(o["loja"], []).append(o)
    return [o for rodada in zip_longest(*grupos.values()) for o in rodada if o]


@app.route("/ofertas")
def ofertas():
    loja = request.args.get("loja", "")
    minimo = request.args.get("desconto", 0, type=int)
    ordem = request.args.get("ordem", "")
    lista = [o for o in buscar_ofertas_todas()
             if (not loja or o["loja"] == loja) and o["desconto"] >= minimo]
    lista = sorted(lista, key=ORDENS[ordem]) if ordem in ORDENS else _intercalar(lista)
    paginas = max(1, -(-len(lista) // POR_PAGINA))
    pagina = min(max(1, request.args.get("pagina", 1, type=int)), paginas)
    inicio = (pagina - 1) * POR_PAGINA
    return render_template("ofertas.html", ofertas=juntar(lista[inicio:inicio + POR_PAGINA]),
                           lojas=LOJAS_OFERTAS, loja=loja, minimo=minimo, ordem=ordem,
                           pagina=pagina, paginas=paginas)


@app.template_global()
def id_oferta(o):
    return hashlib.sha1(o["link"].encode()).hexdigest()[:12]


@app.route("/oferta/<codigo>")
def oferta(codigo):
    achada = next((o for o in buscar_ofertas_todas() if id_oferta(o) == codigo), None)
    if not achada:
        abort(404)
    return render_template("oferta.html", o=juntar([achada])[0])


@app.route("/giftcards")
def giftcards():
    return render_template("giftcards.html", cards=GIFTCARDS)


@app.route("/sobre")
def sobre():
    return render_template("sobre.html")

@app.route("/privacidade")
def privacidade():
    return render_template("privacidade.html")


# ---------- agenda (.ics) ----------

def _ics_texto(t):
    return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics(jogos):
    agora = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    linhas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Hypelist//PT-BR//EN",
              "CALSCALE:GREGORIAN", "X-WR-CALNAME:Hypelist - Lançamentos"]
    for j in jogos:
        if not j.get("data"):
            continue
        fim = j["data"] + timedelta(days=1)
        linhas += ["BEGIN:VEVENT", f"UID:jogo-{j['id']}@hypelist", f"DTSTAMP:{agora}",
                   f"DTSTART;VALUE=DATE:{j['data']:%Y%m%d}", f"DTEND;VALUE=DATE:{fim:%Y%m%d}",
                   f"SUMMARY:Lançamento: {_ics_texto(j['nome'])}", "END:VEVENT"]
    linhas.append("END:VCALENDAR")
    return "\r\n".join(linhas) + "\r\n"


def _resposta_ics(jogos, arquivo):
    return Response(_ics(jogos), mimetype="text/calendar",
                    headers={"Content-Disposition": f"attachment; filename={arquivo}"})


@app.route("/calendario.ics")
def agenda_geral():
    return _resposta_ics(calendario_completo(), "hypelist.ics")


@app.route("/jogo/<int:id_jogo>/agenda.ics")
def agenda_jogo(id_jogo):
    j = detalhe(id_jogo)
    if not j or not j["data"]:
        abort(404)
    return _resposta_ics([j], f"jogo-{id_jogo}.ics")


# ---------- SEO e erros ----------

@app.route("/robots.txt")
def robots():
    return Response(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n",
                    mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap():
    rotas = ["inicio", "noticias", "animes", "calendario", "ofertas", "sobre", "privacidade"]
    urls = [SITE_URL + url_for(r) for r in rotas]
    urls += [SITE_URL + url_for("plataforma", slug=s) for s in MENU_PLATAFORMAS]
    urls += [SITE_URL + url_for("noticia", id_noticia=n["id"]) for n in buscar_noticias() + buscar_animes() if n.get("id")]
    urls += [SITE_URL + url_for("jogo", id_jogo=j["id"]) for j in calendario_completo()[:100]]
    corpo = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    return Response('<?xml version="1.0" encoding="UTF-8"?>'
                    f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{corpo}</urlset>',
                    mimetype="application/xml")


@app.errorhandler(404)
def nao_achou(_):
    return render_template("erro.html", codigo=404, titulo="Página não encontrada",
                           msg="Esse endereço não existe ou o jogo não foi encontrado."), 404


@app.errorhandler(RawgIndisponivel)
def rawg_fora(_):
    # 503 diz ao Google "volte depois"; com 404 ele tiraria a página do índice
    return render_template("erro.html", codigo=503, titulo="Dados indisponíveis no momento",
                           msg="Não conseguimos carregar este jogo agora. Tente de novo em alguns minutos."), 503, {"Retry-After": "300"}


@app.errorhandler(500)
def erro_interno(_):
    return render_template("erro.html", codigo=500, titulo="Algo deu errado",
                           msg="Tente de novo em alguns minutos."), 500


if __name__ == "__main__":
    from livereload import Server

    app.config["TEMPLATES_AUTO_RELOAD"] = True
    servidor = Server(app.wsgi_app)
    servidor.watch("templates/*.html")
    servidor.watch("static/*.css")
    servidor.serve(port=5000)