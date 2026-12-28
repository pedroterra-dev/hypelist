"""Histórico de preços de PlayStation e Xbox.
O GitHub Actions roda este arquivo e grava historico.json; o site só lê."""
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from .nintendo import ofertas_nintendo
from urllib.request import Request, urlopen

from .consoles import ofertas_playstation, ofertas_xbox
from .rawg import hoje, pegar

ARQUIVO = Path("historico.json")


def atualizar(historico, ofertas, lojas_completas, dia):
    """lojas_completas: lojas lidas até o fim. Só nelas a ausência de um jogo significa algo."""
    for o in ofertas:
        item = historico.setdefault(o["link"], {"nome": o["nome"], "loja": o["loja"], "pontos": []})
        item["cheio"], item["visto"] = o["de"], dia.isoformat()
        pontos = item["pontos"]
        if not pontos or pontos[-1][1] != o["por"]:      # só grava quando o preço muda
            pontos.append([dia.isoformat(), o["por"]])
    # sumiu das ofertas há 3 dias: considera que voltou ao preço cheio
    for item in historico.values():
        visto = date.fromisoformat(item["visto"])
        if (item["loja"] in lojas_completas and (dia - visto).days >= 3
                and item["pontos"][-1][1] < item["cheio"]):
            item["pontos"].append([(visto + timedelta(days=1)).isoformat(), item["cheio"]])


def _baixar(arquivo="historico.json", ramo="precos"):
    url = f"https://api.github.com/repos/pedroterra-dev/hypelist/contents/{arquivo}?ref={ramo}"
    pedido = Request(url, headers={
        "User-Agent": "Hypelist",
        "Accept": "application/vnd.github.raw+json",
        "Authorization": f"Bearer {os.environ.get('NOTICIAS_TOKEN', '')}",
    })
    with urlopen(pedido, timeout=10) as resposta:
        return json.load(resposta)


def baixar_ofertas():
    try:
        return _baixar("ofertas.json")
    except Exception:
        local = Path("ofertas.json")
        if not local.exists():
            raise
        return json.loads(local.read_text(encoding="utf-8"))


def _resumo(item, dia):
    pontos = [(date.fromisoformat(d), p) for d, p in item["pontos"]]
    inicio = pontos[0][0]
    total = max((dia - inicio).days, 1)
    topo = max([item["cheio"]] + [p for _, p in pontos]) or 1
    y = lambda preco: round(55 - preco / topo * 50, 1)
    caminho = f"M0 {y(pontos[0][1])}"
    for d, p in pontos[1:]:
        caminho += f"H{round((d - inicio).days / total * 200, 1)}V{y(p)}"
    data_menor, menor = min(pontos, key=lambda x: x[1])
    return {"menor": menor, "menor_data": data_menor.strftime("%d/%m/%Y"),
            "desde": inicio.strftime("%d/%m/%Y"), "caminho": caminho + "H200",
            "y_cheio": y(item["cheio"]), "topo": topo,
            "mudancas": [(d.strftime("%d/%m/%Y"), p) for d, p in reversed(pontos)]}


def menor_registrado(item, preco):
    """True se o preço atual é o menor já visto. Só vale depois de alguma mudança de preço:
    com um registro só, qualquer preço seria "o menor"."""
    pontos = [p for _, p in item["pontos"]]
    return len(pontos) > 1 and preco <= min(pontos)


def juntar(ofertas):
    """Cola o histórico em cada oferta (sem alterar a lista que está no cache)."""
    historico, dia = pegar("historico", _baixar, (), {}), hoje()
    return [{**o, "historico": _resumo(historico[o["link"]], dia)} if o["link"] in historico else o
            for o in ofertas]


if __name__ == "__main__":
    historico = json.loads(ARQUIVO.read_text(encoding="utf-8")) if ARQUIVO.exists() else {}
    ofertas, lojas_ok, lojas_completas = [], [], []
    for loja, buscar in (("PlayStation", ofertas_playstation), ("Xbox", ofertas_xbox),
                         ("Nintendo", ofertas_nintendo)):
        try:
            lista, completa = buscar(limite=None)
            ofertas += lista
            lojas_ok.append(loja)
            if completa:
                lojas_completas.append(loja)
            print(f"{loja}: {len(lista)} ofertas, leitura {'completa' if completa else 'PARCIAL'}")
        except Exception as erro:
            print(f"{loja}: falhou ({erro!r})")
    if not ofertas:
        sys.exit("Nenhuma oferta coletada; histórico mantido como estava.")
    atualizar(historico, ofertas, lojas_completas, hoje())
    ARQUIVO.write_text(json.dumps(historico, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
    vitrine = []
    for loja in lojas_ok:                          # 300 maiores descontos de cada loja
        vitrine += [o for o in ofertas if o["loja"] == loja][:300]
    for o in vitrine:
        o["menor_registrado"] = menor_registrado(historico[o["link"]], o["por"])
    Path("ofertas.json").write_text(json.dumps(vitrine, ensure_ascii=False), encoding="utf-8")
    print(f"{len(ofertas)} ofertas lidas, {len(historico)} jogos no histórico")