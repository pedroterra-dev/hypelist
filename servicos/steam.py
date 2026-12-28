"""Completa a página do jogo com dados da loja da Steam: descrição em português,
imagens, trailer e preço em reais.

A Steam não documenta estes endereços: eles podem mudar sem aviso. Se falharem, a página
continua funcionando só com a RAWG.
"""
import html
import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LOJA = "https://store.steampowered.com"
TIMEOUT = 6
MAX_DESCRICAO = 1800
MAX_PARAGRAFOS = 7
MAX_FOTOS = 8

# parágrafos de propaganda que não descrevem o jogo
PROPAGANDA = re.compile(r"pré-venda|pre-order|desconto|lista de desejos|wishlist|discord|siga-nos|newsletter"
                        r"|twitter|instagram|https?://", re.I)
PORTUGUES = re.compile(r"\b(?:você|não|uma|com|para|seu|sua|dos|das|pelo|pela|é|são|em|um|os)\b", re.I)


def _json(caminho, **params):
    pedido = Request(f"{LOJA}{caminho}?{urlencode(params)}", headers={"User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=TIMEOUT) as resposta:
        return json.load(resposta)


ROMANOS = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}


def _norm(texto):
    """'Titan Quest™ II' e 'Titan Quest 2' -> 'titanquest2'."""
    palavras = re.findall(r"[^\W_]+", re.sub(r"[™®©]", "", texto or "").lower())
    return "".join(ROMANOS.get(p, p) for p in palavras)


def _sem_parenteses(nome):
    """A RAWG diferencia jogos de mesmo nome assim: 'Clutch (2027)', 'Exodus (Archetype Entertainment)'."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", nome or "").strip()


def _paragrafos(bruto):
    texto = re.sub(r"<(?:br|/p|/h\d|/li|/ul)[^>]*>", "\n", bruto or "", flags=re.I)
    texto = html.unescape(re.sub(r"<[^>]+>", " ", texto))
    linhas = [re.sub(r"\s+", " ", x).strip() for x in texto.split("\n")]
    # títulos soltos de imagem e propaganda ficam de fora
    return [x for x in linhas if len(x) >= 40 and not PROPAGANDA.search(x)]


def em_portugues(texto):
    palavras = len(texto.split())
    return palavras > 0 and len(PORTUGUES.findall(texto)) / palavras >= 0.08


def _descricao(dados):
    partes = [html.unescape(dados.get("short_description") or "").strip()]
    tamanho = len(partes[0])
    for p in _paragrafos(dados.get("about_the_game")):
        if _norm(p) in _norm(" ".join(partes)):
            continue
        if tamanho + len(p) > MAX_DESCRICAO or len(partes) >= MAX_PARAGRAFOS:
            break
        partes.append(p)
        tamanho += len(p)
    return "\n".join(p for p in partes if p)


def _mesmo_jogo(dados, data):
    """Evita confundir jogos de mesmo nome (o original e o relançamento, por exemplo)."""
    if dados.get("type") not in ("game", "dlc"):
        return False
    if any(str(g.get("id")) == "70" for g in dados.get("genres") or []):
        return True                    # acesso antecipado: a RAWG traz a data da versão final
    lancamento = dados.get("release_date") or {}
    ano = re.search(r"\b(?:19|20)\d\d\b", lancamento.get("date") or "")
    if data and ano:
        return abs(data.year - int(ano[0])) <= 1
    if data and lancamento.get("coming_soon"):
        from .rawg import hoje
        return (hoje() - data).days < 365
    return True


def buscar_na_steam(nome, data):
    """{} se o jogo não estiver na Steam ou se ela não responder."""
    try:
        nome = _sem_parenteses(nome)
        alvo = _norm(nome)
        if not alvo:
            return {}
        # em inglês, porque a loja traduz alguns títulos; sem pontuação, porque ela atrapalha a busca
        termo = " ".join(re.findall(r"[^\W_]+", nome))
        itens = _json("/api/storesearch/", term=termo, l="english", cc="BR").get("items") or []
        candidatos = [i["id"] for i in itens if i.get("type") == "app" and _norm(i.get("name")) == alvo]
        dados = {}
        for app_id in candidatos[:3]:
            resposta = (_json("/api/appdetails", appids=app_id, l="brazilian", cc="br") or {}).get(str(app_id)) or {}
            if resposta.get("success") and _mesmo_jogo(resposta.get("data") or {}, data):
                dados = resposta["data"]
                break
        if not dados:
            return {}
    except Exception as erro:
        print(f"Steam: sem dados de {nome!r}: {erro!r}")
        return {}
    video = next((v for v in dados.get("movies") or [] if v.get("hls_h264")), {})
    return {
        "link": f"{LOJA}/app/{app_id}/?l=brazilian",
        "descricao": _descricao(dados),
        "fotos": [f["path_full"] for f in dados.get("screenshots") or [] if f.get("path_full")][:MAX_FOTOS],
        "trailer": video.get("hls_h264") or "",
        "trailer_capa": video.get("thumbnail") or "",
        "preco": "Grátis" if dados.get("is_free") else (dados.get("price_overview") or {}).get("final_formatted") or "",
        "generos": [g["description"] for g in dados.get("genres") or [] if g.get("description")],
        "devs": dados.get("developers") or [],
        "publishers": dados.get("publishers") or [],
        "site": dados.get("website") or "",
    }
