import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ARQUIVO_CHAVE = Path(__file__).with_name("chave_rawg.txt")
PLATAFORMAS = {"PlayStation": 2, "PC": 1, "Nintendo Switch": 7, "Xbox": 3}

TIMEOUT = 5            # segundos de espera por chamada à RAWG
TTL_OK = 3600          # dados bons ficam 1 hora no cache
TTL_ERRO = 300         # depois de uma falha, só tenta de novo após 5 minutos

cache = {}             # chave -> (hora, jogos, deu_certo)
trava = threading.Lock()


def ler_chave():
    """Prefere a variável de ambiente RAWG_API_KEY; usa o arquivo como alternativa."""
    chave = os.environ.get("RAWG_API_KEY", "").strip()
    if chave:
        return chave
    if ARQUIVO_CHAVE.exists():
        return ARQUIVO_CHAVE.read_text(encoding="utf-8-sig").strip()
    raise RuntimeError("Chave da RAWG não encontrada: defina RAWG_API_KEY ou crie chave_rawg.txt")


def buscar(plataforma=None, quantos=24):
    hoje = date.today()
    params = {
        "key": ler_chave(),
        "dates": f"{hoje},{hoje + timedelta(days=365)}",
        "ordering": "-added",
        "page_size": quantos,
    }
    if plataforma:
        params["parent_platforms"] = plataforma
    pedido = Request(f"https://api.rawg.io/api/games?{urlencode(params)}",
                     headers={"User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=TIMEOUT) as resposta:
        dados = json.load(resposta)

    jogos = []
    for j in dados["results"]:
        if not j.get("released"):
            continue
        data = date.fromisoformat(j["released"])
        jogos.append({
            "nome": j["name"],
            "data": data,
            "imagem": j.get("background_image"),
            "plataforma": ", ".join(p["platform"]["name"] for p in j.get("platforms") or []),
            "faltam": (data - hoje).days,
        })
    return sorted(jogos, key=lambda j: j["data"])


def _fresco(chave):
    item = cache.get(chave)
    if not item:
        return False
    hora, _, deu_certo = item
    return time.time() - hora < (TTL_OK if deu_certo else TTL_ERRO)


def _atualizar(chave, args):
    try:
        cache[chave] = (time.time(), buscar(*args), True)
    except Exception as erro:
        print(f"Erro na RAWG ({chave}): {erro!r}")
        # Guarda a falha para não tentar a cada visita e mantém os dados antigos, se houver.
        antigos = cache.get(chave, (0, [], False))[1]
        cache[chave] = (time.time(), antigos, False)


def obter(pedidos):
    """pedidos: {chave: argumentos}. Atualiza em paralelo só o que está vencido."""
    with trava:
        vencidos = {c: a for c, a in pedidos.items() if not _fresco(c)}
        if vencidos:
            with ThreadPoolExecutor(max_workers=len(vencidos)) as pool:
                for c, a in vencidos.items():
                    pool.submit(_atualizar, c, a)
    return {c: cache[c][1] for c in pedidos}


def _pedidos_plataformas():
    return {nome: (numero, 8) for nome, numero in PLATAFORMAS.items()}


def proximos():
    return obter({"geral": ()})["geral"]


def por_plataforma():
    return obter(_pedidos_plataformas())


def tudo():
    """Home: busca a lista geral e as 4 plataformas juntas, em paralelo."""
    pedidos = {"geral": (), **_pedidos_plataformas()}
    dados = obter(pedidos)
    geral = dados.pop("geral")
    return geral, dados