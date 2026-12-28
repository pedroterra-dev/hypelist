import json
import os
import sqlite3
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .historico import _baixar
from .rawg import jogo_do_site, pegar

BANCO = "/tmp/hypelist.db" if os.environ.get("VERCEL") else "hypelist.db"
MAX_CARACTERES = 5000   # descrições enormes são cortadas para economizar a cota gratuita


def _con():
    con = sqlite3.connect(BANCO)
    con.execute("CREATE TABLE IF NOT EXISTS traducoes (chave TEXT PRIMARY KEY, texto TEXT NOT NULL)")
    return con


def _deepl(texto):
    chave = os.environ.get("DEEPL_API_KEY", "").strip()
    if not chave:
        print("DEEPL_API_KEY não definida: descrição fica em inglês")
        return None
    dominio = "api-free.deepl.com" if chave.endswith(":fx") else "api.deepl.com"
    dados = urlencode({"text": texto, "source_lang": "EN", "target_lang": "PT-BR"}).encode()
    pedido = Request(f"https://{dominio}/v2/translate", data=dados, headers={
        "Authorization": f"DeepL-Auth-Key {chave}", "User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=15) as resposta:
        return json.load(resposta)["translations"][0]["text"]


def caracteres_livres():
    """Quantos caracteres ainda restam na cota do DeepL neste período."""
    chave = os.environ.get("DEEPL_API_KEY", "").strip()
    dominio = "api-free.deepl.com" if chave.endswith(":fx") else "api.deepl.com"
    pedido = Request(f"https://{dominio}/v2/usage", headers={
        "Authorization": f"DeepL-Auth-Key {chave}", "User-Agent": "Hypelist"})
    with urlopen(pedido, timeout=15) as resposta:
        uso = json.load(resposta)
    return uso["character_limit"] - uso["character_count"]


def _cortar(texto):
    if len(texto) <= MAX_CARACTERES:
        return texto
    fim = texto.rfind(". ", 0, MAX_CARACTERES)
    return texto[:fim + 1] if fim > 0 else texto[:MAX_CARACTERES]


def _publicadas():
    """Traduções feitas pelo robô (servicos/traduzir_jogos.py) e guardadas no branch traducoes."""
    return pegar("traducoes", _baixar, ("traducoes.json", "traducoes"), {})


def traduzir_jogo(id_jogo, texto):
    """Inglês -> português do Brasil. Devolve (texto, foi_traduzido).

    1. usa a tradução permanente, feita pelo robô;
    2. se ainda não existir, usa a guardada no banco local;
    3. só chama o DeepL para jogos listados no site, para que ninguém gaste a cota
       abrindo /jogo/<número qualquer>. Nos outros casos, fica o texto em inglês."""
    if not texto:
        return texto, False
    pronta = _publicadas().get(str(id_jogo))
    if pronta:
        return pronta, True
    chave = f"jogo-{id_jogo}"
    con = _con()
    try:
        linha = con.execute("SELECT texto FROM traducoes WHERE chave=?", (chave,)).fetchone()
        if linha:
            return linha[0], True
        if not jogo_do_site(id_jogo):
            return texto, False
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