import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from rawg import pegar

LOJAS = {"1": "Steam", "25": "Epic Games"}


def _baixar():
    params = {"storeID": "1,25", "onSale": 1, "sortBy": "Deal Rating", "pageSize": 24}
    pedido = Request("https://www.cheapshark.com/api/1.0/deals?" + urlencode(params),
                     headers={"User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=5) as resposta:
        dados = json.load(resposta)
    ofertas = []
    for d in dados:
        try:
            de, por = float(d["normalPrice"]), float(d["salePrice"])
        except (KeyError, ValueError):
            continue
        if de <= 0:
            continue
        ofertas.append({
            "nome": d["title"],
            "loja": LOJAS.get(d.get("storeID"), "Loja"),
            "de": de,
            "por": por,
            "desconto": round((1 - por / de) * 100),
            "link": "https://www.cheapshark.com/redirect?dealID=" + d["dealID"],
        })
    return ofertas


def buscar_ofertas():
    return pegar("ofertas", _baixar, (), [])