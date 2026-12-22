import hashlib
import os
import re
import secrets
import sqlite3
import time
from servicos.historico import juntar
from flask.sessions import SecureCookieSessionInterface
from datetime import datetime, timedelta, timezone
from itertools import groupby
from servicos.traducao import traduzir

from dotenv import load_dotenv
load_dotenv()

from flask import Flask, Response, abort, flash, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect

from servicos.emails import enviar
from servicos.noticias import (ANIME_FEEDS, FEEDS, TEMAS_ANIME, buscar_animes, buscar_noticia,
                      buscar_noticias, tempo_relativo)
from markupsafe import Markup
from servicos.ofertas import brl, buscar_ofertas, buscar_ofertas_todas
from servicos.rawg import PLATAFORMAS, calendario_completo, detalhe, home as dados_home, jogos_da_plataforma

app = Flask(__name__)
_chave = os.environ.get("SECRET_KEY")
if not _chave:
    raise RuntimeError("Defina SECRET_KEY no .env (local) ou nas variáveis de ambiente (hospedagem).")
app.secret_key = _chave
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
CSRFProtect(app)

BANCO = "/tmp/hypelist.db" if os.environ.get("VERCEL") else "hypelist.db"
SITE_URL = os.environ.get("SITE_URL", "http://localhost:5000").rstrip("/")
EMAIL_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
         "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]

# Coloque em "link" o endereço da loja (ou seu link de afiliado)
GIFTCARDS = [
    {"nome": "Steam", "valores": [20, 50, 100], "link": ""},
    {"nome": "PlayStation", "valores": [60, 100, 250], "link": ""},
    {"nome": "Xbox", "valores": [50, 100, 200], "link": ""},
]


def conectar():
    con = sqlite3.connect(BANCO)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS alertas_v2 (
        email TEXT NOT NULL, jogo TEXT NOT NULL,
        token TEXT NOT NULL, confirmado INTEGER NOT NULL DEFAULT 0,
        avisado INTEGER NOT NULL DEFAULT 0, criado TEXT NOT NULL,
        UNIQUE(email, jogo))""")
    return con

# limite simples de alertas por IP (em memória): 5 por hora
_tentativas = {}


def ip_cliente():
    return request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()


def limite_excedido(ip, maximo=5, janela=3600):
    agora = time.time()
    if len(_tentativas) > 5000:
        _tentativas.clear()
    recentes = [h for h in _tentativas.get(ip, []) if agora - h < janela]
    if len(recentes) >= maximo:
        _tentativas[ip] = recentes
        return True
    recentes.append(agora)
    _tentativas[ip] = recentes
    return False

def dias(n):
    """Filtro: 0 -> 'hoje', 1 -> 'amanhã', 5 -> 'em 5 dias'."""
    if n is None:
        return ""
    if n < 0:
        return "já saiu"
    if n == 0:
        return "hoje"
    return "amanhã" if n == 1 else f"em {n} dias"


app.jinja_env.filters["tempo"] = tempo_relativo
app.jinja_env.filters["dias"] = dias
app.jinja_env.filters["brl"] = brl


@app.template_global()
def abrir(n):
    """Atributos do link de uma notícia: página própria do Hypelist (se tiver id) ou o site de origem."""
    if n.get("id"):
        return Markup('href="%s"') % url_for("noticia", id_noticia=n["id"])
    return Markup('href="%s" target="_blank" rel="noopener noreferrer"') % n["link"]

@app.context_processor
def injetar_noticias():
        return {"ticker": buscar_noticias()[:8], "fontes": FEEDS, "fontes_anime": ANIME_FEEDS,
            "giftcards_ativo": any(c["link"] for c in GIFTCARDS),
            "site_url": SITE_URL}

# ---------- cache na CDN da Vercel ----------
# Só páginas iguais para todo mundo (sem formulário/CSRF): jogo e ofertas ficam de fora.
PAGINAS_CACHEAVEIS = {"inicio", "noticias", "noticia", "calendario", "animes", "plataforma", "giftcards", "privacidade", "sobre", "oferta"}


@app.after_request
def cache_na_cdn(resp):
    if (request.method == "GET" and resp.status_code == 200
            and request.endpoint in PAGINAS_CACHEAVEIS
            and "session" not in request.cookies):
        resp.headers["Cache-Control"] = "public, max-age=0, s-maxage=300, stale-while-revalidate=3600"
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
    lista_ofertas = buscar_ofertas()
    gratis = next((o for o in lista_ofertas if o.get("gratis")), None)
    pagas = [o for o in lista_ofertas if not o.get("gratis")]
    melhor = pagas[0] if pagas else None
    ofertas_destaque = pagas[1:5]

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
    return render_template("plataforma.html", titulo=titulo,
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
    j["descricao"], j["traduzida"] = traduzir(f"jogo-{id_jogo}", j["descricao"])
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
    return render_template("jogo.html", j=j, ld=ld)


@app.route("/noticias")
def noticias():
    return render_template("noticias.html", noticias=buscar_noticias())

@app.route("/noticia/<id_noticia>")
def noticia(id_noticia):
    n = buscar_noticia(id_noticia)
    if not n:
        abort(404)
    relacionadas = [x for x in buscar_noticias()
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


@app.route("/ofertas")
def ofertas():
    return render_template("ofertas.html", ofertas=juntar(buscar_ofertas_todas()))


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


# ---------- alertas (com confirmação e cancelamento) ----------

def _volta():
    destino = request.form.get("volta", "")
    seguro = destino.startswith("/") and not destino.startswith("//") and "\\" not in destino
    return destino if seguro else url_for("ofertas")


@app.route("/alerta", methods=["POST"])
def criar_alerta():
    if limite_excedido(ip_cliente()):
        flash("Muitas tentativas. Tente de novo mais tarde.")
        return redirect(_volta())
    email = request.form.get("email", "").strip().lower()[:200]
    nome_jogo = request.form.get("jogo", "").strip()[:120]
    if not (EMAIL_OK.match(email) and nome_jogo and request.form.get("aceito")):
        flash("Informe o jogo, um e-mail válido e aceite a política de privacidade.")
        return redirect(_volta())

    con = conectar()
    with con:
        con.execute("INSERT OR IGNORE INTO alertas_v2 (email, jogo, token, criado) VALUES (?,?,?,?)",
                    (email, nome_jogo, secrets.token_urlsafe(24),
                     datetime.now(timezone.utc).isoformat()))
        linha = con.execute("SELECT token, confirmado FROM alertas_v2 WHERE email=? AND jogo=?",
                            (email, nome_jogo)).fetchone()
    con.close()

    if linha["confirmado"]:
        flash("Esse alerta já está ativo.")
    else:
        enviar(email, f"Confirme seu alerta no Hypelist: {nome_jogo}",
               f"Para receber o aviso quando {nome_jogo} entrar em promoção, confirme aqui:\n"
               f"{SITE_URL}{url_for('confirmar_alerta', token=linha['token'])}\n\n"
               f"Se não foi você, ignore esta mensagem.\n"
               f"Cancelar: {SITE_URL}{url_for('cancelar_alerta', token=linha['token'])}")
        flash("Enviamos um e-mail para você confirmar o alerta.")
    return redirect(_volta())


def _alterar(token, sql, mensagem):
    con = conectar()
    with con:
        afetadas = con.execute(sql, (token,)).rowcount
    con.close()
    flash(mensagem if afetadas else "Link inválido ou já utilizado.")
    return redirect(url_for("ofertas"))


@app.route("/alerta/confirmar/<token>")
def confirmar_alerta(token):
    return _alterar(token, "UPDATE alertas_v2 SET confirmado=1 WHERE token=?",
                    "Alerta confirmado! Avisaremos por e-mail.")


@app.route("/alerta/cancelar/<token>")
def cancelar_alerta(token):
    return _alterar(token, "DELETE FROM alertas_v2 WHERE token=?",
                    "Alerta cancelado e e-mail removido.")


@app.errorhandler(CSRFError)
def csrf_erro(_):
    flash("Sua sessão expirou. Tente de novo.")
    return redirect(_volta())

# ---------- tarefa agendada (ex.: Cron da Vercel) ----------

@app.route("/cron/alertas")
def cron_alertas():
    segredo = os.environ.get("CRON_SECRET", "")
    if not segredo or request.headers.get("Authorization") != f"Bearer {segredo}":
        abort(401)
    from servicos.alertas import verificar
    return {"enviados": verificar(conectar, SITE_URL)}

# ---------- SEO e erros ----------

@app.route("/robots.txt")
def robots():
    return Response(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n",
                    mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap():
    rotas = ["inicio", "noticias", "animes", "calendario", "ofertas", "giftcards", "sobre", "privacidade"]
    urls = [SITE_URL + url_for(r) for r in rotas]
    urls += [SITE_URL + url_for("plataforma", slug=s) for s in MENU_PLATAFORMAS]
    urls += [SITE_URL + url_for("noticia", id_noticia=n["id"]) for n in buscar_noticias() if n.get("id")]
    urls += [SITE_URL + url_for("jogo", id_jogo=j["id"]) for j in calendario_completo()[:100]]
    corpo = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    return Response('<?xml version="1.0" encoding="UTF-8"?>'
                    f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{corpo}</urlset>',
                    mimetype="application/xml")


@app.errorhandler(404)
def nao_achou(_):
    return render_template("erro.html", codigo=404, titulo="Página não encontrada",
                           msg="Esse endereço não existe ou o jogo não foi encontrado."), 404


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