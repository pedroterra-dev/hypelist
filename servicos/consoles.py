"""Ofertas de PlayStation e Xbox (já em reais, sem conversão de dólar).

As lojas não têm API oficial e gratuita: os endereços podem mudar sem aviso.
Para testar sozinho:  py -m servicos.consoles
"""
import json
import re
import base64
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

TIMEOUT = 10
MAX_BYTES = 6_000_000
MAX_OFERTAS = None
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def _pedir(url):
    pedido = Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})
    with urlopen(pedido, timeout=TIMEOUT) as resposta:
        return resposta.read(MAX_BYTES).decode("utf-8", errors="replace")


def _preco(valor):
    """'R$ 1.299,90' -> 1299.9 (None se não for um preço)."""
    if isinstance(valor, (int, float)):
        return float(valor)
    limpo = re.sub(r"[^\d,.]", "", valor or "")
    if not limpo:
        return None
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    try:
        return float(limpo)
    except ValueError:
        return None


def _desconto(de, por):
    """Desconto em %. Só jogo grátis chega a 100: R$ 0,01 aparece como 99%."""
    valor = round((1 - por / de) * 100)
    return min(valor, 99) if por > 0 else 100


def _oferta(nome, de, por, loja, imagem, link, retrato):
    """Mesmo formato das ofertas da CheapShark (ver ofertas.py)."""
    if not nome or de is None or por is None or de <= 0 or por >= de:
        return None
    return {
        "nome": nome, "imagem": imagem or "", "imagem_reserva": "", "retrato": retrato,
        "loja": loja, "de": de, "por": por,
        "de_brl": round(de, 2), "por_brl": round(por, 2),
        "desconto": _desconto(de, por), "gratis": por <= 0, "link": link,
    }


def _finalizar(ofertas, limite=MAX_OFERTAS):
    vistos, unicas = set(), []
    for o in sorted(ofertas, key=lambda o: o["desconto"], reverse=True):
        if o["nome"] not in vistos:
            vistos.add(o["nome"])
            unicas.append(o)
    return unicas[:limite]


def _tentar(func, *args):
    """Chama de novo uma vez se falhar, para um tropeço da rede não interromper a leitura."""
    try:
        return func(*args)
    except Exception:
        time.sleep(1)
        return func(*args)


# As funções ofertas_*() devolvem (ofertas, completa). "completa" é False quando a leitura
# parou no meio: aí não dá para concluir que um jogo ausente saiu da promoção.

# ---------------------------------------------------------------- PlayStation
# As promoções são descobertas na página de ofertas. PSN_CATEGORIA é só a reserva.
# Só o PSN_HASH precisa ser trocado à mão, se a Sony mudar o site.
PSN_API = "https://web.np.playstation.com/api/graphql/v1/op"
PSN_PAGINA_OFERTAS = "https://store.playstation.com/pt-br/pages/deals"
PSN_CATEGORIA = "83d148a1-8387-4055-9bb6-4cffdf505036"
PSN_HASH = "88c0b9a1273c6d320c51cd73e390924e21ae28bf09f01cde8b84b1034b16cd03"
PSN_PAGINAS = 400                                  # trava de segurança (24 jogos por página)
UUID_RX = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
NAO_JOGO = ("CONSUMABLE", "VIRTUAL", "AVATAR", "THEME")


def _categorias_psn():
    return [
        "3f772501-f6f8-49b7-abac-874a88ca4897",  # categoria padrão antiga
        PSN_CATEGORIA,                           # promoção atual
    ]


def _pagina_api_psn(categoria, offset, tamanho):
    params = {
        "operationName": "categoryGridRetrieve",
        "variables": json.dumps({"id": categoria,
                                 "pageArgs": {"size": tamanho, "offset": offset},
                                 "sortBy": None, "filterBy": [], "facetOptions": []}),
        "extensions": json.dumps({"persistedQuery": {"version": 1, "sha256Hash": PSN_HASH}}),
    }
    pedido = Request(f"{PSN_API}?{urlencode(params)}", headers={
        "User-Agent": UA,
        "Content-Type": "application/json",
        "x-apollo-operation-name": "categoryGridRetrieve",
        "x-psn-store-locale-override": "pt-BR",
    })
    with urlopen(pedido, timeout=TIMEOUT) as resposta:
        dados = json.loads(resposta.read(MAX_BYTES))
    grade = (dados.get("data") or {}).get("categoryGridRetrieve")
    if grade is None and offset:
        raise RuntimeError("PS Store: página sem dados")   # erro no meio da lista
    return (grade or {}).get("products") or []


def _ofertas_da_categoria(categoria):
    ofertas, tamanho = [], 24
    for pagina in range(PSN_PAGINAS):
        try:
            produtos = _tentar(_pagina_api_psn, categoria, pagina * tamanho, tamanho)
        except Exception as erro:
            # 400/404 na primeira página: o ID não é mais uma promoção. O resto é falha de leitura.
            id_invalido = (pagina == 0 and isinstance(erro, HTTPError) and erro.code in (400, 404))
            return ofertas, id_invalido
        for p in produtos:
            preco = p.get("price") or {}
            classe = str(p.get("storeDisplayClassification") or "").upper()
            if not p.get("id") or any(x in classe for x in NAO_JOGO):
                continue
            imagem = next((m["url"] + "?w=460" for m in p.get("media") or []
                           if m.get("role") in ("MASTER", "GAMEHUB_COVER_ART") and m.get("url")), "")
            o = _oferta(p.get("name"), _preco(preco.get("basePrice")),
                        _preco(preco.get("discountedPrice")), "PlayStation", imagem,
                        f"https://store.playstation.com/pt-br/product/{p['id']}", retrato=True)
            if o:
                ofertas.append(o)
        if len(produtos) < tamanho:
            return ofertas, True
    return ofertas, False                         # bateu na trava: pode haver mais jogos


def ofertas_playstation(limite=MAX_OFERTAS):
    categorias = _categorias_psn()
    with ThreadPoolExecutor(max_workers=5) as pool:
        resultados = list(pool.map(_ofertas_da_categoria, categorias))
    listas = [lista for lista, _ in resultados]
    print(f"PS Store: {sum(bool(l) for l in listas)} de {len(categorias)} IDs com ofertas")
    ofertas = [o for lista in listas for o in lista]
    if not ofertas:
        raise RuntimeError("PS Store: nenhuma oferta (o PSN_HASH pode ter mudado)")
    return _finalizar(ofertas, limite), all(completa for _, completa in resultados)


# ----------------------------------------------------------------------- Xbox
# API usada pela página xbox.com/games/browse (não é oficial e pode mudar).
XBOX_API = "https://emerald.xboxservices.com/xboxcomfd/browse?locale=pt-BR"
XBOX_PAGINAS = 300                                 # trava de segurança (25 jogos por página)
XBOX_FILTRO = base64.b64encode(json.dumps(
    {"orderby": {"id": "orderby", "choices": [{"id": "DiscountPercentage desc"}]}}
).encode()).decode()


def _pagina_xbox(continuacao):
    corpo = {"Filters": XBOX_FILTRO, "ReturnFilters": False,
             "ChannelKeyToBeUsedInResponse": "LIST",
             "EncodedCT": continuacao, "ChannelId": ""}
    pedido = Request(XBOX_API, data=json.dumps(corpo).encode(), headers={
        "User-Agent": UA,
        "Content-Type": "application/json",
        "x-ms-api-version": "1.1",
        "ms-cv": "hypelist.1",
    })
    with urlopen(pedido, timeout=20) as resposta:
        return json.loads(resposta.read(MAX_BYTES))


def _oferta_xbox(p):
    skus = (p.get("specificPrices") or {}).get("purchaseable") or []
    sku = next((s for s in skus if s.get("skuId") == p.get("preferredSkuId")),
               skus[0] if skus else None)
    if not sku or not p.get("productId"):
        return None
    imagens = p.get("images") or {}
    imagem, retrato = "", True
    for tipo, em_pe in (("superHeroArt", False), ("boxArt", True), ("poster", True)):
        url = (imagens.get(tipo) or {}).get("url")
        if url:
            imagem, retrato = url + ("&" if "?" in url else "?") + "w=460", em_pe
            break
    return _oferta(p.get("title"), _preco(sku.get("msrp")), _preco(sku.get("listPrice")),
                   "Xbox", imagem,
                   f"https://www.xbox.com/pt-BR/games/store/-/{p['productId']}", retrato)


def ofertas_xbox(limite=MAX_OFERTAS):
    # A lista vem do maior desconto para o menor: duas páginas seguidas sem nenhuma
    # oferta significam que as promoções acabaram.
    ofertas, continuacao, completa, sem_oferta = [], "", False, 0
    for pagina in range(XBOX_PAGINAS):
        try:
            dados = _tentar(_pagina_xbox, continuacao)
        except Exception:
            if pagina == 0:
                raise
            break                                  # fica com o que já leu
        produtos = dados.get("productSummaries") or []
        achadas = [o for o in map(_oferta_xbox, produtos) if o]
        ofertas += achadas
        sem_oferta = 0 if achadas else sem_oferta + 1
        continuacao = ((dados.get("channels") or {}).get("LIST") or {}).get("encodedCT")
        if not produtos or not continuacao or sem_oferta == 2:
            completa = True
            break
    if not ofertas:
        raise RuntimeError("Xbox: nenhuma oferta encontrada")
    return _finalizar(ofertas, limite), completa


if __name__ == "__main__":
    for nome, func in (("PlayStation", ofertas_playstation), ("Xbox", ofertas_xbox)):
        try:
            lista, completa = func()
            print(f"{nome}: {len(lista)} oferta(s), leitura {'completa' if completa else 'PARCIAL'}")
            for o in lista[:3]:
                print(f"   -{o['desconto']}%  {o['nome']}  R$ {o['por_brl']:.2f} (de R$ {o['de_brl']:.2f})")
        except Exception as erro:
            print(f"{nome}: FALHOU -> {erro!r}")