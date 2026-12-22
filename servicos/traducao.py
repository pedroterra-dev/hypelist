import json
import os
import sqlite3
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BANCO = "/tmp/hypelist.db" if os.environ.get("VERCEL") else "hypelist.db"
MAX_CARACTERES = 5000   # descrições enormes são cortadas para economizar a cota gratuita


def _con():
    con = sqlite3.connect(BANCO)
    con.execute("CREATE TABLE IF NOT EXISTS traducoes (chave TEXT PRIMARY KEY, texto TEXT NOT NULL)")
    return con


def _deepl(texto):
    chave = os.environ.get("DEEPL_API_KEY", "").strip()
    if not chave:
        return None
    dominio = "api-free.deepl.com" if chave.endswith(":fx") else "api.deepl.com"
    dados = urlencode({"text": texto, "source_lang": "EN", "target_lang": "PT-BR"}).encode()
    pedido = Request(f"https://{dominio}/v2/translate", data=dados, headers={
        "Authorization": f"DeepL-Auth-Key {chave}", "User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=15) as resposta:
        return json.load(resposta)["translations"][0]["text"]


def _cortar(texto):
    if len(texto) <= MAX_CARACTERES:
        return texto
    fim = texto.rfind(". ", 0, MAX_CARACTERES)
    return texto[:fim + 1] if fim > 0 else texto[:MAX_CARACTERES]


def traduzir(chave, texto):
    """Inglês -> português do Brasil. Devolve (texto, foi_traduzido).

    A tradução fica guardada no banco: cada jogo é traduzido uma única vez
    (poupa a cota do DeepL e deixa a página rápida). Se algo falhar,
    devolve o texto original em inglês."""
    if not texto:
        return texto, False
    con = _con()
    try:
        linha = con.execute("SELECT texto FROM traducoes WHERE chave=?", (chave,)).fetchone()
        if linha:
            return linha[0], True
        try:
            traduzido = _deepl(_cortar(texto))
        except Exception as erro:
            print(f"Erro ao traduzir {chave}: {erro!r}")
            return texto, False
        if not traduzido:
            return texto, False
        with con:
            con.execute("INSERT OR REPLACE INTO traducoes (chave, texto) VALUES (?, ?)",
                        (chave, traduzido))
        return traduzido, True
    finally:
        con.close()