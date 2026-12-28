import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .descricoes import CANCELADOS
from .steam import buscar_na_steam

ARQUIVO_CHAVE = Path(__file__).resolve().parent.parent / "chave_rawg.txt"
PLATAFORMAS = {"PC": 1, "PlayStation": 2, "Xbox": 3, "Nintendo Switch": 7}

TIMEOUT = 10
TTL_OK = 3600       # dados bons ficam 1 hora
TTL_ERRO = 300      # depois de falha, tenta de novo em 5 minutos
MAX_CACHE = 400

cache = {}          # chave -> {"hora", "dados", "ok"}
atualizando = set()
trava = threading.Lock()


class RawgIndisponivel(Exception):
    """A RAWG não respondeu: diferente de "o jogo não existe"."""


def hoje():
    return datetime.now(ZoneInfo("America/Sao_Paulo")).date()


def ler_chave():
    chave = os.environ.get("RAWG_API_KEY", "").strip()
    if chave:
        return chave
    if ARQUIVO_CHAVE.exists():
        return ARQUIVO_CHAVE.read_text(encoding="utf-8-sig").strip()
    raise RuntimeError("Chave da RAWG não encontrada: defina RAWG_API_KEY no .env")


def miniatura(url, largura=600, altura=400):
    """Pede à RAWG uma versão menor da imagem (carrega bem mais rápido)."""
    if url and "/media/games/" in url:
        return url.replace("/media/games/", f"/media/crop/{largura}/{altura}/games/", 1)
    return url


def _get(caminho, **params):
    params["key"] = ler_chave()
    pedido = Request(f"https://api.rawg.io/api/{caminho}?{urlencode(params)}",
                     headers={"User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=TIMEOUT) as resposta:
        return json.load(resposta)


# ---------- buscas ----------

def buscar(plataforma=None, quantos=24, paginas=1, dias=365):
    inicio = hoje()
    jogos = []
    for pagina in range(1, paginas + 1):
        params = {
            "dates": f"{inicio},{inicio + timedelta(days=dias)}",
            "ordering": "-added",
            "page_size": min(quantos, 40),
            "page": pagina,
        }
        if plataforma:
            params["parent_platforms"] = plataforma
        try:
            dados = _get("games", **params)
        except Exception as erro:
            if not jogos:
                raise
            print(f"RAWG: parei na página {pagina}: {erro!r}")
            break                                  # mostra o que já veio
        for j in dados["results"]:
            if not j.get("released") or j["id"] in CANCELADOS:
                continue
            data = date.fromisoformat(j["released"])
            jogos.append({
                "id": j["id"],
                "nome": j["name"],
                "data": data,
                "imagem": miniatura(j.get("background_image")),
                "imagem_grande": j.get("background_image"),
                "plataforma": ", ".join(p["platform"]["name"] for p in j.get("platforms") or []),
                "parents": [p["platform"]["slug"] for p in j.get("parent_platforms") or []],
                "faltam": (data - inicio).days,
            })
        if not dados.get("next"):
            break
    return sorted(jogos, key=lambda j: j["data"])


def buscar_por_nome(texto):
    """Jogos com esse nome (busca do topo), já lançados ou não."""
    jogos = []
    for j in _get("games", search=texto, page_size=12)["results"]:
        data = date.fromisoformat(j["released"]) if j.get("released") else None
        jogos.append({
            "id": j["id"], "nome": j["name"], "data": data,
            "imagem": miniatura(j.get("background_image")),
            "plataforma": ", ".join(p["platform"]["name"] for p in j.get("platforms") or []),
            "faltam": (data - hoje()).days if data else None,
        })
    return jogos


def _opcional(caminho, **params):
    try:
        return _get(caminho, **params).get("results", [])
    except Exception:
        return []


def _link_seguro(valor):
    """Só aceita http(s): os dados da RAWG são editados pela comunidade."""
    valor = (valor or "").strip()
    return valor if valor.lower().startswith(("http://", "https://")) else ""


def buscar_detalhe(id_jogo):
    try:
        j = _get(f"games/{id_jogo}")
    except HTTPError as erro:
        if erro.code == 404:
            return None                 # o jogo realmente não existe
        raise
    data = date.fromisoformat(j["released"]) if j.get("released") else None
    with ThreadPoolExecutor(max_workers=3) as pool:
        fotos = pool.submit(_opcional, f"games/{id_jogo}/screenshots", page_size=6)
        videos = pool.submit(_opcional, f"games/{id_jogo}/movies")
        steam = pool.submit(buscar_na_steam, j["name"], data).result()
        fotos, videos = fotos.result(), videos.result()
    fotos = [f["image"] for f in fotos if f.get("image")]
    video = ""
    if videos:
        arquivos = videos[0].get("data") or {}
        video = arquivos.get("max") or arquivos.get("480") or ""
    return {
        "id": j["id"],
        "nome": j["name"],
        "descricao": (j.get("description_raw") or "").strip(),
        "data": data,
        "faltam": (data - hoje()).days if data else None,
        "imagem": j.get("background_image"),
        "nota": j.get("metacritic"),
        "site": _link_seguro(j.get("website")) or _link_seguro(steam.get("site")),
        "generos": [g["name"] for g in j.get("genres") or []] or steam.get("generos", []),
        "plataformas": [p["platform"]["name"] for p in j.get("platforms") or []],
        "devs": [d["name"] for d in j.get("developers") or []] or steam.get("devs", []),
        "publishers": [p["name"] for p in j.get("publishers") or []] or steam.get("publishers", []),
        "fotos": fotos if len(fotos) >= 3 else steam.get("fotos") or fotos,
        "steam": steam,
        "video": video,
    }


# ---------- cache que não trava a visita ----------

def _atualizar(chave, func, args, vazio):
    try:
        dados, ok = func(*args), True
    except Exception as erro:
        print(f"Erro na RAWG ({chave}): {erro!r}")
        dados, ok = cache.get(chave, {}).get("dados", vazio), False
    with trava:
        cache[chave] = {"hora": time.time(), "dados": dados, "ok": ok}
        atualizando.discard(chave)
        if len(cache) > MAX_CACHE:
            for velha in sorted(cache, key=lambda c: cache[c]["hora"])[:MAX_CACHE // 4]:
                del cache[velha]
    return dados


def pegar(chave, func, args=(), vazio=None):
    """Primeira vez: espera. Depois: devolve o cache na hora e atualiza ao fundo."""
    item = cache.get(chave)
    if item is None:
        return _atualizar(chave, func, args, vazio)
    if time.time() - item["hora"] >= (TTL_OK if item["ok"] else TTL_ERRO):
        with trava:
            ja_atualizando = chave in atualizando
            atualizando.add(chave)
        if not ja_atualizando:
            threading.Thread(target=_atualizar, args=(chave, func, args, vazio),
                             daemon=True).start()
    return item["dados"]


def obter_varios(pedidos):
    """pedidos: {chave: (func, args, vazio)}. Busca tudo em paralelo."""
    with ThreadPoolExecutor(max_workers=len(pedidos)) as pool:
        futuros = {c: pool.submit(pegar, c, *p) for c, p in pedidos.items()}
        return {c: f.result() for c, f in futuros.items()}


# ---------- funções usadas pelo app ----------

def home():
    pedidos = {
        "geral-24": (buscar, (None, 24), []),
        "mes": (buscar, (None, 8, 1, 30), []),
        **{f"plat-{nome}": (buscar, (numero, 8), []) for nome, numero in PLATAFORMAS.items()},
    }
    d = obter_varios(pedidos)
    return d["geral-24"], d["mes"], {nome: d[f"plat-{nome}"] for nome in PLATAFORMAS}


def procurar(texto):
    """Devolve (jogos, deu_certo)."""
    chave = "busca-" + texto.lower()
    jogos = pegar(chave, buscar_por_nome, (texto,), [])
    return jogos, cache.get(chave, {}).get("ok", False)


def jogos_da_plataforma(numero):
    return pegar(f"plat-{numero}-40", buscar, (numero, 40), [])


def calendario_completo():
    return pegar("calendario", buscar, (None, 40, 3), [])


def jogo_do_site(id_jogo):
    """True se o jogo aparece em alguma lista do site (início, plataformas ou calendário)."""
    listas = [i["dados"] for c, i in list(cache.items())
              if c.startswith(("geral-", "mes", "plat-")) and i["dados"]]
    return any(j["id"] == id_jogo for lista in listas + [calendario_completo()] for j in lista)


def detalhe(id_jogo):
    """Dados do jogo, ou None se ele não existe. Se a RAWG falhar, levanta RawgIndisponivel."""
    chave = f"jogo-{id_jogo}"
    item = cache.get(chave)
    if item and item["dados"] is None and not item["ok"] and time.time() - item["hora"] >= TTL_ERRO:
        cache.pop(chave, None)          # falhou antes e não há nada para mostrar: tenta de novo já
    dados = pegar(chave, buscar_detalhe, (id_jogo,), None)
    if dados is None and not cache.get(chave, {}).get("ok"):
        raise RawgIndisponivel(chave)
    return dados