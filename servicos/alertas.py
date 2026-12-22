import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .emails import enviar
from .ofertas import brl, cotacao

DESCONTO_MINIMO = 30  # só avisa se o desconto for de pelo menos 30%


def melhor_oferta(jogo):
    params = {"title": jogo, "onSale": 1, "pageSize": 10}
    pedido = Request("https://www.cheapshark.com/api/1.0/deals?" + urlencode(params),
                     headers={"User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=10) as resposta:
        ofertas = json.load(resposta)
    certas = [o for o in ofertas
              if jogo.lower() in o["title"].lower() and float(o["savings"]) >= DESCONTO_MINIMO]
    return max(certas, key=lambda o: float(o["savings"]), default=None)


def verificar(conectar, site_url):
    """Confere os alertas confirmados e envia os e-mails. Devolve quantos foram enviados."""
    con = conectar()
    enviados = 0
    try:
        alertas = con.execute(
            "SELECT rowid, * FROM alertas_v2 WHERE confirmado=1 AND avisado=0").fetchall()
        for a in alertas:
            try:
                o = melhor_oferta(a["jogo"])
            except Exception as erro:
                print("Erro ao consultar:", a["jogo"], repr(erro))
                continue
            if not o:
                continue
            texto = (f"{o['title']} está com {float(o['savings']):.0f}% de desconto "
                     f"({brl(float(o['salePrice']) * cotacao())}).\n"
                     f"https://www.cheapshark.com/redirect?dealID={o['dealID']}\n\n"
                     f"Cancelar alerta: {site_url}/alerta/cancelar/{a['token']}")
            if enviar(a["email"], f"Hypelist: {a['jogo']} em promoção", texto):
                with con:
                    con.execute("UPDATE alertas_v2 SET avisado=1 WHERE rowid=?", (a["rowid"],))
                enviados += 1
    finally:
        con.close()
    return enviados