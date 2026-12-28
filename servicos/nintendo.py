import json
from urllib.request import Request, urlopen

from .consoles import MAX_OFERTAS, _finalizar, _oferta

# Busca usada pela loja nintendo.com/pt-br (não é oficial e pode mudar).
APP_ID = "U3B6GR4UA3"
CHAVE = "a29c6927638bfd8cee23993e51e721c9"      # chave pública de busca do site
URL = f"https://{APP_ID}-dsn.algolia.net/1/indexes/store_game_pt_br_price_asc/query"
IMAGENS = "https://assets.nintendo.com/image/upload/c_fill,w_460/q_auto/f_auto/"


def _consultar(menor, maior):
    corpo = {"filters": 'topLevelFilters:"Promoções"',
             "numericFilters": [f"price.regPrice>={menor}", f"price.regPrice<{maior}"],
             "hitsPerPage": 1000,
             "attributesToRetrieve": ["title", "url", "price", "productImage"]}
    pedido = Request(URL, data=json.dumps(corpo).encode(), headers={
        "x-algolia-application-id": APP_ID, "x-algolia-api-key": CHAVE,
        "Content-Type": "application/json"})
    with urlopen(pedido, timeout=20) as resposta:
        return json.load(resposta)


def _jogos(menor=0, maior=2000):
    """A busca devolve no máximo 1000 por vez: se passar disso, divide a faixa de preço."""
    dados = _consultar(menor, maior)
    if dados["nbHits"] > len(dados["hits"]) and maior - menor > 0.01:
        meio = round((menor + maior) / 2, 3)
        return _jogos(menor, meio) + _jogos(meio, maior)
    return dados["hits"]


def ofertas_nintendo(limite=MAX_OFERTAS):
    ofertas = []
    for j in _jogos():
        preco = j.get("price") or {}
        de = preco.get("regPrice")
        por = preco.get("salePrice") or preco.get("finalPrice")
        if not de or por is None or not j.get("url"):
            continue
        imagem = j.get("productImage") or ""
        if imagem and not imagem.startswith("http"):
            imagem = IMAGENS + imagem
        o = _oferta(j.get("title"), float(de), float(por), "Nintendo", imagem,
                    "https://www.nintendo.com" + j["url"], False)
        if o:
            ofertas.append(o)
    if not ofertas:
        raise RuntimeError("Nintendo: nenhuma oferta encontrada")
    return _finalizar(ofertas, limite), True      # qualquer falha acima interrompe com erro


if __name__ == "__main__":
    lista, _ = ofertas_nintendo(limite=None)
    print(f"Nintendo: {len(lista)} oferta(s)")
    for o in lista[:3]:
        print(f"   -{o['desconto']}%  {o['nome']}  R$ {o['por_brl']:.2f} (de R$ {o['de_brl']:.2f})")