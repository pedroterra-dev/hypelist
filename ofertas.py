import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from consoles import ofertas_playstation, ofertas_xbox
from rawg import _get, miniatura, obter_varios, pegar

LOJAS = {"1": "Steam", "25": "Epic Games"}

# Usada só se nenhuma API de câmbio responder e ainda não houver cotação guardada.
COTACAO_RESERVA = 5.50


def _json(url, timeout=5):
    pedido = Request(url, headers={"User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=timeout) as resposta:
        return json.load(resposta)


def _cotacao():
    """Dólar -> real. Tenta uma API e, se falhar, a outra."""
    fontes = [
        ("https://economia.awesomeapi.com.br/json/last/USD-BRL",
         lambda d: float(d["USDBRL"]["bid"])),
        ("https://open.er-api.com/v6/latest/USD",
         lambda d: float(d["rates"]["BRL"])),
    ]
    for url, extrair in fontes:
        try:
            valor = extrair(_json(url))
            if valor > 0:
                return valor
        except Exception as erro:
            print(f"Erro no câmbio ({url}): {erro!r}")
    raise RuntimeError("nenhuma API de câmbio respondeu")


def cotacao():
    """Cotação do dólar em reais (cache de 1 hora, igual ao resto do site)."""
    return pegar("cotacao", _cotacao, (), COTACAO_RESERVA)


def brl(valor):
    """1234.5 -> 'R$ 1.234,50'"""
    texto = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return "R$ " + texto


# tira "Deluxe Edition", "Ultimate Collection" etc. para achar o jogo na RAWG
SUFIXOS = re.compile(
    r"\s*[-:–]?\s*\b(deluxe|ultimate|premium|elite|complete|definitive|enhanced|digital|"
    r"collection|edition|goty|game of the year|bundle)\b.*$", re.I)


def _norm(texto):
    return re.sub(r"[^a-z0-9]", "", texto.lower())


def _capa_rawg(titulo):
    """Capa horizontal do jogo na RAWG ('' se não achar um jogo com o mesmo nome)."""
    busca = SUFIXOS.sub("", titulo).strip(" -:–") or titulo
    try:
        resultados = _get("games", search=busca, page_size=5).get("results", [])
    except Exception as erro:
        print(f"Erro ao buscar capa de {titulo!r}: {erro!r}")
        return ""
    alvo = _norm(busca)
    for j in resultados:
        nome = _norm(j.get("name", ""))
        if j.get("background_image") and nome and (alvo in nome or nome in alvo):
            return miniatura(j["background_image"], 460, 215)
    return ""


def _baixar():
    params = {"storeID": "1,25", "onSale": 1, "sortBy": "Deal Rating", "pageSize": 48}
    dados = _json("https://www.cheapshark.com/api/1.0/deals?" + urlencode(params))
    taxa = cotacao()
    ofertas = []
    for d in dados:
        try:
            de, por = float(d["normalPrice"]), float(d["salePrice"])
        except (KeyError, ValueError):
            continue
        if de <= 0:
            continue
        app_id = d.get("steamAppID")
        capa_steam = (f"https://cdn.cloudflare.steamstatic.com/steam/apps/{app_id}/header.jpg"
                      if app_id and app_id != "0" else "")
        ofertas.append({
            "nome": d["title"],
            "imagem": capa_steam or d.get("thumb", ""),
            "imagem_reserva": d.get("thumb", ""),
            "retrato": False,
            "loja": LOJAS.get(d.get("storeID"), "Loja"),
            "de": de,
            "por": por,
            "de_brl": round(de * taxa, 2),
            "por_brl": round(por * taxa, 2),
            "desconto": round((1 - por / de) * 100),            "gratis": por <= 0,
            "link": "https://www.cheapshark.com/redirect?dealID=" + d["dealID"],
        })

    # jogos sem capa da Steam (Epic): a CheapShark só dá pôster em pé, então busca na RAWG
    faltando = [o for o in ofertas if not o["imagem"] or o["imagem"] == o["imagem_reserva"]]
    if faltando:
        with ThreadPoolExecutor(max_workers=8) as pool:
            capas = list(pool.map(
                lambda o: pegar("capa-" + o["nome"], _capa_rawg, (o["nome"],), ""), faltando))
        for o, capa in zip(faltando, capas):
            if capa:
                o["imagem"] = capa
            else:
                o["retrato"] = True      # último recurso: pôster inteiro sobre fundo escuro
    return ofertas


def buscar_ofertas():
    """Só Steam e Epic (usada na página inicial)."""
    return pegar("ofertas", _baixar, (), [])


def buscar_ofertas_todas():
    """Steam, Epic, PlayStation e Xbox (página Ofertas). Cada fonte tem o seu cache;
    se uma falhar, as outras continuam aparecendo."""
    d = obter_varios({
        "ofertas": (_baixar, (), []),
        "ofertas-ps": (ofertas_playstation, (), []),
        "ofertas-xbox": (ofertas_xbox, (), []),
    })
    return d["ofertas"] + d["ofertas-ps"] + d["ofertas-xbox"]