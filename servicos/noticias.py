import html
import json
import os
import re
import threading
import time
from defusedxml.ElementTree import fromstring
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
from urllib.request import Request, urlopen

# Fontes que alimentam a API de notícias (api-noticias/main.py). Esta lista serve só
# para o crédito no rodapé e para os botões de filtro; as notícias em si vêm da API,
# já reescritas em português. Se trocar os feeds da API, ajuste esta lista também.
FEEDS = [
    {"fonte": "Eurogamer", "site": "https://www.eurogamer.net"},
    {"fonte": "PC Gamer", "site": "https://www.pcgamer.com"},
    {"fonte": "GamesRadar", "site": "https://www.gamesradar.com"},
    {"fonte": "Tom's Hardware", "site": "https://www.tomshardware.com"},
    {"fonte": "TechPowerUp", "site": "https://www.techpowerup.com"},
    {"fonte": "VideoCardz", "site": "https://videocardz.com"},
]

# Endereço da API de notícias. Local: http://localhost:8000. Em produção, coloque o
# endereço público dela na variável de ambiente NOTICIAS_API_URL.
NOTICIAS_API_URL = os.environ.get("NOTICIAS_API_URL", "http://localhost:8000").rstrip("/")
API_FEED = {"fonte": "API Hypelist", "api": True, "excluir_url": []}

# Feeds da aba Animes. São sites só de anime, então o filtro de palavras bloqueadas
# (filme, netflix...) não vale para eles: "sem_filtro" desliga esse filtro.
# Fontes de anime: também entram pela API (api-noticias/main.py). Aqui são só o crédito.
ANIME_FEEDS = [
    {"fonte": "Anime News Network", "site": "https://www.animenewsnetwork.com"},
    {"fonte": "MyAnimeList", "site": "https://myanimelist.net"},
    {"fonte": "Anime Corner", "site": "https://animecorner.me"},
]

# Assuntos da aba Animes (filtros da página). Vale o começo da palavra: "dublad" pega
# dublado, dublada, dublagem...
TEMAS_ANIME = {
    "Dublagem": ["dublad", "dublagem"],
    "Trailer": ["trailer", "teaser", "vídeo promocional", "clipe"],
    "Estreia": ["estreia", "estreará", "estreiam", "data de estreia", "ganha data", "retorno"],
    "Mangá": ["mangá", "manga"],
}
TEMA_RX = {
    nome: re.compile(r"(?<!\w)(?:" + "|".join(re.escape(p) for p in palavras) + ")", re.IGNORECASE)
    for nome, palavras in TEMAS_ANIME.items()
}

# Os dois sites também falam de cinema e séries; notícias com estas palavras no título
# ou no resumo são ignoradas.
PALAVRAS_BLOQUEADAS = ["filme", "filmes", "cinema", "cinemas", "netflix", "hbo max",
                       "disney+", "prime video", "bilheteria"]

# Notícias com estas palavras no título vão para a categoria "Hardware".
PALAVRAS_HARDWARE = ["monitor", "processador", "placa de vídeo", "placa-mãe", "gpu", "cpu",
                     "amd", "intel", "nvidia", "geforce", "radeon", "ryzen", "notebook",
                     "ssd", "headset", "teclado", "mouse", "geekbench", "smartphone", "oled"]
HARDWARE = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(p) for p in PALAVRAS_HARDWARE) + r")(?!\w)",
    re.IGNORECASE)
PALAVRAS_PLATAFORMA = {
    "PlayStation": ["playstation", "ps5", "ps4", "ps plus"],
    "Xbox": ["xbox", "game pass"],
    "Nintendo": ["nintendo", "switch", "zelda", "mario", "pokémon", "pokemon"],
    "PC": ["steam", "epic games", "pc"],
}
PLATAFORMA_RX = {
    nome: re.compile(r"(?<!\w)(?:" + "|".join(re.escape(p) for p in palavras) + r")(?!\w)",
                     re.IGNORECASE)
    for nome, palavras in PALAVRAS_PLATAFORMA.items()
}
TIMEOUT = 5              # segundos de espera por feed
TTL_OK = 900             # notícias ficam 15 minutos no cache
TTL_ERRO = 300           # depois de uma falha, só tenta de novo em 5 minutos
MAX_BYTES = 3_000_000    # tamanho máximo aceito por feed
MAX_NOTICIAS = 50
TAMANHO_RESUMO = 160

NS_MEDIA = "{http://search.yahoo.com/mrss/}"
NS_CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
NS_ATOM = "{http://www.w3.org/2005/Atom}"
NS_DC = "{http://purl.org/dc/elements/1.1/}"

BLOQUEIO = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(p) for p in PALAVRAS_BLOQUEADAS) + r")(?!\w)",
    re.IGNORECASE)

cache = {}               # fonte -> (hora, noticias, deu_certo)
trava = threading.Lock()

# ---------- imagem de reserva (og:image da própria matéria) ----------
# Quando o feed não traz imagem, abrimos a matéria e pegamos a imagem de compartilhamento.

OG_TIMEOUT = 2
OG_BYTES = 300_000
OG_FALHAS = {}           # link -> hora da falha
OG_ESPERA = 3600         # depois de uma falha, só tenta a mesma matéria de novo em 1 hora
OG_CACHE = {}            # link -> endereço da imagem ('' se a matéria não tem)
META_RX = re.compile(r"<meta\s[^>]*>", re.I)
ATTR_RX = re.compile(r"""([a-zA-Z:_-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _og_imagem(link):
    if link in OG_CACHE:
        return OG_CACHE[link]
    if time.time() - OG_FALHAS.get(link, 0) < OG_ESPERA:
        return ""
    achada = ""
    try:
        pedido = Request(link, headers={"User-Agent": "Mozilla/5.0 (compatible; Hypelist/1.0)",
                                        "Accept": "text/html"})
        with urlopen(pedido, timeout=OG_TIMEOUT) as resposta:
            trecho = resposta.read(OG_BYTES).decode("utf-8", errors="ignore")
        for tag in META_RX.findall(trecho):
            attrs = {m.group(1).lower(): html.unescape(m.group(2) if m.group(2) is not None else m.group(3))
                     for m in ATTR_RX.finditer(tag)}
            nome = (attrs.get("property") or attrs.get("name") or "").lower()
            if nome in ("og:image", "og:image:url", "twitter:image") and attrs.get("content"):
                achada = _url(urljoin(link, attrs["content"]))
                if achada:
                    break
    except Exception as erro:
        print(f"Sem imagem de reserva para {link}: {erro!r}")
        if len(OG_FALHAS) > 500:
            OG_FALHAS.clear()
        OG_FALHAS[link] = time.time()
        return ""
    if len(OG_CACHE) > 500:
        OG_CACHE.clear()
    OG_CACHE[link] = achada
    return achada


IMAGENS_POR_VISITA = 16   # o que faltar entra nas visitas seguintes, sem deixar a página lenta


def _completar_imagens(noticias):
    faltando = []
    for n in noticias:
        if n["imagem"]:
            continue
        if n["link"] in OG_CACHE:                    # já buscada antes: não gasta uma vaga
            n["imagem"] = OG_CACHE[n["link"]]
        elif time.time() - OG_FALHAS.get(n["link"], 0) >= OG_ESPERA:
            faltando.append(n)
    faltando = faltando[:IMAGENS_POR_VISITA]
    if not faltando:
        return
    with ThreadPoolExecutor(max_workers=IMAGENS_POR_VISITA) as pool:
        for n, imagem in zip(faltando, pool.map(lambda x: _og_imagem(x["link"]), faltando)):
            n["imagem"] = imagem

# ---------- leitura do XML ----------

def _filho(el, *nomes):
    for nome in nomes:
        achado = el.find(nome)
        if achado is not None:
            return achado
    return None


def _texto(el, *nomes):
    achado = _filho(el, *nomes)
    return (achado.text or "").strip() if achado is not None else ""


def limpar(texto):
    """Tira HTML e espaços extras de um trecho de texto."""
    texto = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", texto, flags=re.S | re.I)
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = html.unescape(texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return re.sub(r"\s*O post .{0,300}? apareceu primeiro em .*$", "", texto)


def resumir(texto, limite=TAMANHO_RESUMO):
    if len(texto) <= limite:
        return texto
    corte = texto[:limite].rsplit(" ", 1)[0]
    return corte.rstrip(" ,.;:-") + "…"


def _url(valor):
    """Só aceita endereços http(s); bloqueia coisas como javascript:."""
    valor = (valor or "").strip()
    if valor.startswith("//"):
        valor = "https:" + valor
    return valor if valor.startswith(("http://", "https://")) else ""


def _data(texto):
    if not texto:
        return None
    try:
        data = parsedate_to_datetime(texto)
    except (TypeError, ValueError):
        try:
            data = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        except ValueError:
            return None
    if data.tzinfo is None:
        data = data.replace(tzinfo=timezone.utc)
    return data


def _imagem(item, bruto):
    for el in item.iter():
        if el.tag in (NS_MEDIA + "content", NS_MEDIA + "thumbnail"):
            tipo, medio = el.get("type", ""), el.get("medium", "")
            if (el.tag.endswith("thumbnail") or medio == "image"
                    or tipo.startswith("image") or (not tipo and not medio)):
                if _url(el.get("url")):
                    return _url(el.get("url"))
        elif el.tag == "enclosure" and el.get("type", "").startswith("image"):
            if _url(el.get("url")):
                return _url(el.get("url"))
    achado = re.search(r'<img[^>]+src=["\']([^"\']+)', bruto, flags=re.I)
    return _url(html.unescape(achado.group(1))) if achado else ""


def _ler_item(item, feed):
    titulo = limpar(_texto(item, "title", NS_ATOM + "title"))
    if item.tag == NS_ATOM + "entry":
        link = ""
        for l in item.findall(NS_ATOM + "link"):
            if l.get("rel", "alternate") == "alternate":
                link = l.get("href", "")
                break
    else:
        link = _texto(item, "link") or _texto(item, "guid")
    link = _url(link)
    if not titulo or not link:
        return None

    descricao = _texto(item, "description", NS_ATOM + "summary")
    conteudo = _texto(item, NS_CONTENT + "encoded", NS_ATOM + "content")
    resumo = resumir(limpar(descricao or conteudo))
    return {
        "titulo": titulo,
        "resumo": resumo,
        # usado pelos filtros PlayStation / Xbox / Nintendo / PC da página Notícias
        "plataformas": "" if feed.get("categoria") else " ".join(
            nome for nome, rx in PLATAFORMA_RX.items() if rx.search(titulo + " " + resumo)),
        # usado pelos filtros de assunto da aba Animes
        "temas": " ".join(nome for nome, rx in TEMA_RX.items()
                            if rx.search(titulo + " " + resumo)) if feed.get("categoria") else "",
        "link": link,
        "imagem": _imagem(item, conteudo + " " + descricao),
        "data": _data(_texto(item, "pubDate", NS_ATOM + "published",
                             NS_ATOM + "updated", NS_DC + "date")),
        "fonte": feed["fonte"],
        "categoria": feed.get("categoria")
                     or ("Hardware" if HARDWARE.search(titulo) else "Jogos"),
    }


def _bloqueada(noticia, feed):
    link = noticia["link"].lower()
    if any(trecho in link for trecho in feed.get("excluir_url", [])):
        return True
    if feed.get("sem_filtro"):
        return False
    return bool(BLOQUEIO.search(noticia["titulo"] + " " + noticia["resumo"]))


def _baixar_api(feed):
    """Lê as notícias já reescritas da API do Hypelist."""
    url = "https://api.github.com/repos/pedroterra-dev/hypelist/contents/noticias_cache.json?ref=dados"
    pedido = Request(url, headers={
        "User-Agent": "Hypelist/1.0",
        "Accept": "application/vnd.github.raw+json",
        "Authorization": f"Bearer {os.environ.get('NOTICIAS_TOKEN', '')}",
    })
    with urlopen(pedido, timeout=TIMEOUT) as resposta:
        dados = json.loads(resposta.read(MAX_BYTES))
    noticias = []
    for n in dados.values():
        titulo = limpar(n.get("titulo", ""))
        link = _url(n.get("link"))          # link da matéria original (crédito)
        if not titulo or not link:
            continue
        resumo = resumir(limpar(n.get("resumo", "")))
        anime = n.get("categoria") == "anime"
        noticia = {
            "id": n.get("id") or "",         # usado no endereço /noticia/<id> do Hypelist
            "titulo": titulo,
            "resumo": resumo,
            # texto completo reescrito pela IA, dividido em parágrafos
            "paragrafos": [limpar(p) for p in (n.get("texto") or "").split("\n") if limpar(p)],
            "plataformas": "" if anime else " ".join(
                nome for nome, rx in PLATAFORMA_RX.items() if rx.search(titulo + " " + resumo)),
            "temas": " ".join(nome for nome, rx in TEMA_RX.items()
                              if rx.search(titulo + " " + resumo)) if anime else "",
            "link": link,
            "imagem": _url(n.get("imagem")),
            # crédito exigido por RAWG/Pexels: {"texto": "...", "link": "..."}
            "credito_imagem": ({"texto": limpar((n.get("imagem_credito") or {}).get("texto", "")),
                                "link": _url((n.get("imagem_credito") or {}).get("link"))}
                               if n.get("imagem") and n.get("imagem_credito") else None),
            "data": _data(n.get("publicado_em")),
            "fonte": n.get("fonte") or "Hypelist",
            "categoria": "Anime" if anime else "Hardware" if n.get("categoria") == "hardware" else "Jogos",
        }
        if anime or not _bloqueada(noticia, feed):   # mantém o filtro de filme/cinema/série
            noticias.append(noticia)
    return noticias


def _baixar(feed):
    if feed.get("api"):
        return _baixar_api(feed)
    pedido = Request(feed["url"], headers={
        "User-Agent": "Hypelist/1.0 (leitor de RSS)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8",
    })
    with urlopen(pedido, timeout=TIMEOUT) as resposta:
        conteudo = resposta.read(MAX_BYTES)
    raiz = fromstring(conteudo.lstrip())
    itens = raiz.findall(".//item") + raiz.findall(f".//{NS_ATOM}entry")
    noticias = []
    for item in itens:
        noticia = _ler_item(item, feed)
        if noticia and not _bloqueada(noticia, feed):
            noticias.append(noticia)
    _completar_imagens(noticias)
    return noticias


# ---------- cache ----------
# Primeira visita: espera o download. Depois: devolve o cache na hora e
# atualiza ao fundo (mesmo padrão do rawg.py), sem segurar ninguém.

atualizando = set()


def _fresco(fonte):
    item = cache.get(fonte)
    if not item:
        return False
    hora, _, deu_certo = item
    return time.time() - hora < (TTL_OK if deu_certo else TTL_ERRO)


def _atualizar(feed):
    fonte = feed["fonte"]
    try:
        cache[fonte] = (time.time(), _baixar(feed), True)
    except Exception as erro:
        print(f"Erro no feed {fonte}: {erro!r}")
        antigas = cache.get(fonte, (0, [], False))[1]
        cache[fonte] = (time.time(), antigas, False)   # mantém o que já tinha
    finally:
        with trava:
            atualizando.discard(fonte)


def _reunir(feeds):
    """Notícias dos feeds indicados, da mais nova para a mais antiga."""
    primeiros, vencidos = [], []
    with trava:
        for f in feeds:
            nome = f["fonte"]
            if nome not in cache:
                primeiros.append(f)
            elif not _fresco(nome) and nome not in atualizando:
                atualizando.add(nome)
                vencidos.append(f)
    for f in vencidos:
        threading.Thread(target=_atualizar, args=(f,), daemon=True).start()
    if primeiros:
        with ThreadPoolExecutor(max_workers=len(primeiros)) as pool:
            list(pool.map(_atualizar, primeiros))

    vistos, todas = set(), []
    for feed in feeds:
        for noticia in cache.get(feed["fonte"], (0, [], False))[1]:
            if noticia["link"] not in vistos:
                vistos.add(noticia["link"])
                todas.append(noticia)
    minimo = datetime.min.replace(tzinfo=timezone.utc)
    todas.sort(key=lambda n: n["data"] or minimo, reverse=True)
    return todas


def buscar_noticias(limite=MAX_NOTICIAS):
    """Notícias de games (página Notícias, início e faixa "Agora")."""
    return [n for n in _reunir([API_FEED]) if n["categoria"] != "Anime"][:limite]


def buscar_animes():
    """Notícias de anime reescritas pela API (aba Animes)."""
    lista = [n for n in _reunir([API_FEED]) if n["categoria"] == "Anime"][:MAX_NOTICIAS]
    _completar_imagens(lista)
    return lista


def buscar_noticia(id_noticia):
    """Uma notícia da API pelo id (página própria /noticia/<id>)."""
    n = next((n for n in _reunir([API_FEED]) if n.get("id") == id_noticia), None)
    if n:
        _completar_imagens([n])
    return n


def noticias_do_jogo(nome, quantas=3):
    """Notícias que citam o jogo pelo nome (na página do jogo)."""
    if len(nome) < 4:
        return []
    rx = re.compile(r"(?<!\w)" + re.escape(nome) + r"(?!\w)", re.I)
    return [n for n in _reunir([API_FEED]) if n.get("id")
            and rx.search(" ".join([n["titulo"], n["resumo"], *n["paragrafos"]]))][:quantas]


def tempo_relativo(data):
    """Filtro para os templates: 'há 5 min', 'há 3 h', 'há 2 dias'."""
    if not data:
        return ""
    seg = max(0, (datetime.now(timezone.utc) - data).total_seconds())
    if seg < 3600:
        return f"há {max(1, int(seg // 60))} min"
    if seg < 86400:
        return f"há {int(seg // 3600)} h"
    dias = int(seg // 86400)
    if dias < 7:
        return f"há {dias} dia" + ("s" if dias > 1 else "")
    return data.astimezone().strftime("%d/%m/%Y")