"""Ofertas de PlayStation e Xbox (já em reais, sem conversão de dólar).

ATENÇÃO: nenhuma das duas lojas tem API oficial e gratuita. Aqui usamos os mesmos
endereços públicos que os sites delas usam. Eles não são documentados e podem mudar.
Se algo quebrar, o site continua funcionando (as ofertas só deixam de aparecer) e o erro
é mostrado no terminal. Para testar sozinho:  py consoles.py
"""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TIMEOUT = 10
MAX_BYTES = 6_000_000
MAX_OFERTAS = 48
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


def _oferta(nome, de, por, loja, imagem, link, retrato):
    """Mesmo formato das ofertas da CheapShark (ver ofertas.py)."""
    if not nome or de is None or por is None or de <= 0 or por >= de:
        return None
    return {
        "nome": nome, "imagem": imagem or "", "imagem_reserva": "", "retrato": retrato,
        "loja": loja, "de": de, "por": por,
        "de_brl": round(de, 2), "por_brl": round(por, 2),
        "desconto": round((1 - por / de) * 100), "gratis": por <= 0, "link": link,
    }


def _finalizar(ofertas):
    vistos, unicas = set(), []
    for o in sorted(ofertas, key=lambda o: o["desconto"], reverse=True):
        if o["nome"] not in vistos:
            vistos.add(o["nome"])
            unicas.append(o)
    return unicas[:MAX_OFERTAS]


# ---------------------------------------------------------------- PlayStation
# Cada promoção da PS Store tem um endereço de categoria próprio, e a Sony troca isso toda
# hora. Abra https://store.playstation.com/pt-br , clique na promoção atual ("Ofertas")
# e cole o endereço da página em PSN_DEALS_URL no arquivo .env.
PSN_URL_PADRAO = "https://store.playstation.com/pt-br/category/3f772501-f6f8-49b7-abac-874a88ca4897/1"
PSN_PAGINAS = 3
NEXT_RX = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
NAO_JOGO = ("ADD_ON", "ADDON", "CONSUMABLE", "VIRTUAL", "AVATAR", "THEME")
# Descoberta automática: a página fixa de ofertas lista as promoções ativas. Pegamos todo
# identificador (UUID) que aparece nela e testamos cada um como categoria; só entram os que
# devolverem jogos em promoção. Assim não precisa trocar nada a cada campanha nova.
PSN_PAGINA_OFERTAS = "https://store.playstation.com/pt-br/pages/deals"
PSN_MAX_CATEGORIAS = 10
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
CATEGORIA_RX = re.compile(r"/category/(" + UUID + ")", re.I)
UUID_RX = re.compile(UUID, re.I)


def _url_psn():
    url = os.environ.get("PSN_DEALS_URL", "").strip() or PSN_URL_PADRAO
    url = url.split("?")[0].rstrip("/")
    url = re.sub(r"/\d+$", "", url)
    return url + "/{pagina}"


def _achar_estado(obj):
    """Acha o dicionário do Apollo (chaves 'Product:...') dentro do __NEXT_DATA__."""
    if isinstance(obj, dict):
        if any(isinstance(k, str) and k.startswith("Product:") for k in obj):
            return obj
        for v in obj.values():
            achado = _achar_estado(v)
            if achado:
                return achado
    elif isinstance(obj, list):
        for v in obj:
            achado = _achar_estado(v)
            if achado:
                return achado
    return None


def _ofertas_da_pagina_psn(html):
    achado = NEXT_RX.search(html)
    if not achado:
        raise ValueError("página da PS Store sem __NEXT_DATA__ (layout mudou ou acesso bloqueado)")
    estado = _achar_estado(json.loads(achado.group(1)))
    if not estado:
        raise ValueError("não achei produtos nos dados da PS Store (layout mudou?)")

    def resolver(v):
        if isinstance(v, dict) and "__ref" in v:
            return estado.get(v["__ref"]) or {}
        return v or {}

    ofertas = []
    for chave, p in estado.items():
        if not (isinstance(chave, str) and chave.startswith("Product:") and isinstance(p, dict)):
            continue
        preco = resolver(p.get("price"))
        classe = str(p.get("storeDisplayClassification") or "").upper()
        if not preco or any(x in classe for x in NAO_JOGO):
            continue
        imagem = ""
        for m in p.get("media") or []:
            if m.get("type") == "IMAGE" and m.get("role") in ("MASTER", "GAMEHUB_COVER_ART") and m.get("url"):
                imagem = m["url"] + ("&" if "?" in m["url"] else "?") + "w=460"
                break
        o = _oferta(p.get("name"), _preco(preco.get("basePrice")), _preco(preco.get("discountedPrice")),
                    "PlayStation", imagem,
                    f"https://store.playstation.com/pt-br/product/{p.get('id', '')}",
                    retrato=True)      # arte quadrada: aparece inteira sobre fundo escuro
        if o and p.get("id"):
            ofertas.append(o)
    return ofertas


def _categorias_ativas():
    """UUIDs achados na página de ofertas (links de categoria primeiro)."""
    html = _pedir(PSN_PAGINA_OFERTAS)
    ordem = []
    for achado in list(CATEGORIA_RX.finditer(html)) + list(UUID_RX.finditer(html)):
        uuid = (achado.group(1) if achado.re is CATEGORIA_RX else achado.group(0)).lower()
        if uuid not in ordem:
            ordem.append(uuid)
    return ordem[:PSN_MAX_CATEGORIAS]


def _ofertas_da_categoria(modelo):
    """Páginas 1, 2, 3... de uma categoria. Categoria inválida ou vazia -> lista vazia."""
    resultado = []
    for n in range(1, PSN_PAGINAS + 1):
        try:
            lista = _ofertas_da_pagina_psn(_pedir(modelo.format(pagina=n)))
        except Exception as erro:
            if n == 1:
                print(f"PS Store: {modelo.format(pagina=1)} ignorada ({erro!r})")
            break
        if not lista:
            break
        resultado += lista
    return resultado


def ofertas_playstation():
    if os.environ.get("PSN_DEALS_URL", "").strip():
        modelos = [_url_psn()]                       # endereço escolhido por você no .env
    else:
        try:
            ids = _categorias_ativas()
        except Exception as erro:
            print(f"PS Store: não consegui ler a página de ofertas: {erro!r}")
            ids = []
        modelos = [f"https://store.playstation.com/pt-br/category/{u}/{{pagina}}" for u in ids]
        if not modelos:
            modelos = [_url_psn()]                   # reserva: categoria padrão

    with ThreadPoolExecutor(max_workers=len(modelos)) as pool:
        resultados = [o for lista in pool.map(_ofertas_da_categoria, modelos) for o in lista]
    if not resultados:
        raise RuntimeError("PS Store: nenhuma oferta encontrada")   # o cache mantém o que já tinha
    return _finalizar(resultados)

# ----------------------------------------------------------------------- Xbox
XBOX_LISTA = "https://reco-public.rec.mp.microsoft.com/channels/Reco/V8.0/Lists/Computed/Deal"
XBOX_CATALOGO = "https://displaycatalog.mp.microsoft.com/v7.0/products"
XBOX_LOTE = 20
IMAGENS_XBOX = (("SuperHeroArt", False), ("TitledHeroArt", False), ("Screenshot", False),
                ("BoxArt", True), ("Poster", True))


def _ids_xbox():
    params = {"market": "BR", "language": "pt-br", "itemTypes": "Game",
              "deviceFamily": "Windows.Xbox", "count": 120, "skipItems": 0}
    dados = json.loads(_pedir(f"{XBOX_LISTA}?{urlencode(params)}"))
    return [i["Id"] for i in dados.get("Items", []) if i.get("Id")]


def _produtos_xbox(ids):
    params = {"bigIds": ",".join(ids), "market": "BR", "languages": "pt-br",
              "MS-CV": "DGU1mcuYo0WMMp+F.1"}
    return json.loads(_pedir(f"{XBOX_CATALOGO}?{urlencode(params)}")).get("Products", [])


def _imagem_xbox(local):
    por_tipo = {}
    for i in local.get("Images") or []:
        por_tipo.setdefault(i.get("ImagePurpose"), i.get("Uri"))
    for tipo, retrato in IMAGENS_XBOX:
        uri = por_tipo.get(tipo)
        if uri:
            uri = "https:" + uri if uri.startswith("//") else uri
            return uri + ("&" if "?" in uri else "?") + "w=460", retrato
    return "", True


def _oferta_xbox(prod):
    locais = prod.get("LocalizedProperties") or [{}]
    local = locais[0]
    melhor = None
    for sku in prod.get("DisplaySkuAvailabilities") or []:
        for disp in sku.get("Availabilities") or []:
            preco = (disp.get("OrderManagementData") or {}).get("Price") or {}
            lista, cheio = preco.get("ListPrice"), preco.get("MSRP")
            if cheio and lista is not None and lista < cheio and (melhor is None or lista < melhor[0]):
                melhor = (lista, cheio)
    if not melhor or not prod.get("ProductId"):
        return None
    imagem, retrato = _imagem_xbox(local)
    return _oferta(local.get("ProductTitle"), float(melhor[1]), float(melhor[0]), "Xbox", imagem,
                   f"https://www.xbox.com/pt-BR/games/store/-/{prod['ProductId']}", retrato)


def ofertas_xbox():
    ids = _ids_xbox()
    if not ids:
        raise RuntimeError("Xbox: a lista de ofertas veio vazia")
    lotes = [ids[i:i + XBOX_LOTE] for i in range(0, len(ids), XBOX_LOTE)]
    ofertas = []
    with ThreadPoolExecutor(max_workers=min(6, len(lotes))) as pool:
        for produtos in pool.map(_produtos_xbox, lotes):
            for prod in produtos:
                o = _oferta_xbox(prod)
                if o:
                    ofertas.append(o)
    return _finalizar(ofertas)


if __name__ == "__main__":
    # py consoles.py  -> confere se as duas fontes estão respondendo no seu computador
    from dotenv import load_dotenv
    load_dotenv()
    for nome, func in (("PlayStation", ofertas_playstation), ("Xbox", ofertas_xbox)):
        try:
            lista = func()
            print(f"{nome}: {len(lista)} oferta(s)")
            for o in lista[:3]:
                print(f"   -{o['desconto']}%  {o['nome']}  R$ {o['por_brl']:.2f} (de R$ {o['de_brl']:.2f})")
        except Exception as erro:
            print(f"{nome}: FALHOU -> {erro!r}")