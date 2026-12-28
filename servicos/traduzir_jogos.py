"""Robô de traduções: o GitHub Actions roda este arquivo a cada 6 horas.

Traduz as descrições dos jogos que o site mostra e grava traducoes.json, que é
publicado no branch traducoes. O site só lê. Cada jogo é traduzido uma única vez.
Precisa dos segredos RAWG_API_KEY e DEEPL_API_KEY no repositório.
"""
import json
import os
import random
from datetime import date
from pathlib import Path

from .descricoes import DESCRICOES
from .rawg import PLATAFORMAS, _get, buscar
from .steam import buscar_na_steam, em_portugues
from .traducao import _cortar, _deepl, caracteres_livres

ARQUIVO = Path("traducoes.json")
RESERVA = 50_000                # caracteres da cota do DeepL que o robô nunca gasta
MAX_CARACTERES = 150_000        # máximo por execução
MAX_CONSULTAS = 150             # consultas à RAWG por execução


def _ids_do_site():
    ids = {j["id"] for j in buscar(None, 40, 3)}                 # calendário
    outras = [(None, 8, 1, 30)] + [(n, 40) for n in PLATAFORMAS.values()]   # início e plataformas
    for args in outras:
        try:
            ids |= {j["id"] for j in buscar(*args)}
        except Exception as erro:
            print(f"Lista {args}: falhou ({erro!r})")
    return ids


def completar(traducoes):
    faltando = [i for i in _ids_do_site() if str(i) not in traducoes and i not in DESCRICOES]
    random.shuffle(faltando)      # jogos sem descrição não travam a fila
    try:
        limite = min(MAX_CARACTERES, caracteres_livres() - RESERVA)
    except Exception as erro:
        print(f"Não consegui ler a cota do DeepL ({erro!r}); usando um limite menor")
        limite = 12_000
    gastos = novas = prontos = 0
    for id_jogo in faltando[:MAX_CONSULTAS]:
        try:
            j = _get(f"games/{id_jogo}")
            data = date.fromisoformat(j["released"]) if j.get("released") else None
            da_steam = buscar_na_steam(j["name"], data).get("descricao", "")
            if em_portugues(da_steam):
                prontos += 1                  # o site já usa o texto oficial em português
                continue
            texto = _cortar((j.get("description_raw") or "").strip() or da_steam)
            if not texto:
                print(f"SEM DESCRIÇÃO: {j['name']} (/jogo/{id_jogo})")
                continue
            if gastos + len(texto) > limite:
                print("Parei no limite de caracteres")
                break
            traduzido = _deepl(texto)
        except Exception as erro:
            print(f"Jogo {id_jogo}: falhou ({erro!r})")
            continue
        if traduzido:
            traducoes[str(id_jogo)] = traduzido
            gastos += len(texto)
            novas += 1
    print(f"{novas} traduções novas ({gastos} caracteres), {len(traducoes)} no total, "
          f"{prontos} já em português pela Steam, {len(faltando) - novas - prontos} sem tradução")


if __name__ == "__main__":
    traducoes = json.loads(ARQUIVO.read_text(encoding="utf-8")) if ARQUIVO.exists() else {}
    if os.environ.get("RAWG_API_KEY") and os.environ.get("DEEPL_API_KEY"):
        completar(traducoes)
    else:
        print("::warning::Cadastre RAWG_API_KEY e DEEPL_API_KEY em Settings > Secrets and variables > Actions")
    ARQUIVO.write_text(json.dumps(traducoes, ensure_ascii=False), encoding="utf-8")
