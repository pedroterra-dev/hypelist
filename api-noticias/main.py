"""
API de notícias de games e hardware (reescritas em português do Brasil).

Como funciona:
1. Lê feeds RSS públicos (só título + resumo curto que a própria fonte publica).
2. Pede ao Claude para escrever uma notícia ORIGINAL, com palavras próprias,
   usando apenas os fatos do resumo (nada de copiar trechos).
3. Guarda em cache (arquivo JSON) e só reescreve o que ainda é novo.
4. Cada notícia leva o link e o nome da fonte original (crédito).

Rodar:  uvicorn main:app --reload --port 8000
"""

import asyncio
import hashlib
import html
import json
import os
import re
import calendar
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import httpx
from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()

# ----------------------------------------------------------------------------
# Configuração
# ----------------------------------------------------------------------------
PROVEDOR = os.getenv("PROVEDOR", "gemini").lower()  # "gemini" (gratuito) ou "anthropic"
MODELO = os.getenv("MODELO", "claude-haiku-5-5")  # usado se PROVEDOR=anthropic
GEMINI_MODELO = os.getenv("GEMINI_MODELO", "gemini-3.5-flash-lite")  # confira o nome atual no Google AI Studio
GEMINI_CHAVE = os.getenv("GEMINI_API_KEY", "")
PAUSA_ENTRE_LOTES = float(os.getenv("PAUSA_ENTRE_LOTES", "20"))  # respeita o limite do plano gratuito
INTERVALO_MIN = int(os.getenv("INTERVALO_MIN", "30"))  # de quanto em quanto tempo atualiza
POR_FEED = int(os.getenv("POR_FEED", "8"))  # itens lidos de cada feed
MAX_NOVAS_POR_CICLO = int(os.getenv("MAX_NOVAS_POR_CICLO", "20"))  # limita custo
TAMANHO_LOTE = 20  # notícias reescritas por chamada
MAX_NO_CACHE = 400
ORIGENS_PERMITIDAS = os.getenv("ORIGENS_PERMITIDAS", "*").split(",")
CACHE_ARQUIVO = Path(__file__).with_name("noticias_cache.json")

# Confira/ajuste os feeds: alguns sites mudam a URL com o tempo.
FEEDS = [
    # Games
    {"fonte": "Eurogamer", "url": "https://www.eurogamer.net/feed", "categoria": "games"},
    {"fonte": "PC Gamer", "url": "https://www.pcgamer.com/rss/", "categoria": "games"},
    {"fonte": "GamesRadar", "url": "https://www.gamesradar.com/rss/", "categoria": "games"},
    # Hardware
    {"fonte": "Tom's Hardware", "url": "https://www.tomshardware.com/feeds/all", "categoria": "hardware"},
    {"fonte": "TechPowerUp", "url": "https://www.techpowerup.com/rss/news", "categoria": "hardware"},

    # Animes
    {"fonte": "Anime News Network", "url": "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us", "categoria": "anime"},
    {"fonte": "MyAnimeList", "url": "https://myanimelist.net/rss/news.xml", "categoria": "anime"},
    {"fonte": "Anime Corner", "url": "https://animecorner.me/feed/", "categoria": "anime"},
]

PROMPT_SISTEMA = """Você é redator de um site brasileiro de games, hardware e animes.
Vai receber itens com título e resumo de notícias (geralmente em inglês).
Para cada item, escreva uma notícia ORIGINAL em português do Brasil, com suas próprias palavras.

Regras:
- Mantenha nomes de obras, personagens e estúdios; não invente título em português.
- Use somente informações presentes no material recebido. Não invente fatos, números, datas ou citações.
- Não copie frases do original nem traduza literalmente; reescreva a estrutura e o vocabulário.
- Não use trechos entre aspas do original.
- Tom: direto, claro e animado, sem exageros nem clickbait.
- Se o material for escasso, escreva menos em vez de inventar.

Formato de cada notícia:
- "titulo": novo título, até 90 caracteres
- "resumo": 1 frase (até 160 caracteres)
- "texto": 1 a 2 parágrafos curtos

Responda SOMENTE com um JSON válido: uma lista de objetos {"id","titulo","resumo","texto"},
mantendo o "id" recebido. Sem markdown, sem comentários."""

cliente = AsyncAnthropic() if PROVEDOR == "anthropic" else None  # lê ANTHROPIC_API_KEY do ambiente
cache: dict[str, dict] = {}
trava = asyncio.Lock()
ultima_atualizacao: str | None = None


# ----------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------
def limpar_html(texto: str) -> str:
    texto = re.sub(r"<[^>]+>", " ", texto or "")
    texto = html.unescape(texto)
    return re.sub(r"\s+", " ", texto).strip()


def gerar_id(link: str) -> str:
    return hashlib.sha1(link.encode()).hexdigest()[:16]


def data_iso(entrada) -> str:
    t = entrada.get("published_parsed") or entrada.get("updated_parsed")
    if t:
        return datetime.fromtimestamp(calendar.timegm(t), tz=timezone.utc).isoformat()
    return datetime.now(timezone.utc).isoformat()


def achar_imagem(entrada) -> str | None:
    for chave in ("media_content", "media_thumbnail"):
        for m in entrada.get(chave, []) or []:
            if m.get("url"):
                return m["url"]
    for enc in entrada.get("enclosures", []) or []:
        if str(enc.get("type", "")).startswith("image") and enc.get("href"):
            return enc["href"]
    return None


def carregar_cache():
    global cache
    if CACHE_ARQUIVO.exists():
        try:
            cache = json.loads(CACHE_ARQUIVO.read_text(encoding="utf-8"))
        except Exception:
            cache = {}


def salvar_cache():
    itens = sorted(cache.values(), key=lambda n: n["publicado_em"], reverse=True)[:MAX_NO_CACHE]
    cache.clear()
    cache.update({n["id"]: n for n in itens})
    CACHE_ARQUIVO.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


# ----------------------------------------------------------------------------
# Coleta e reescrita
# ----------------------------------------------------------------------------
async def ler_feed(http: httpx.AsyncClient, feed: dict) -> list[dict]:
    try:
        r = await http.get(feed["url"])
        r.raise_for_status()
        parsed = await asyncio.to_thread(feedparser.parse, r.text)
    except Exception as e:
        print(f"[feed] falhou {feed['fonte']}: {e}")
        return []

    itens = []
    for e in parsed.entries[:POR_FEED]:
        link = e.get("link")
        titulo = limpar_html(e.get("title", ""))
        if not link or not titulo:
            continue
        itens.append(
            {
                "id": gerar_id(link),
                "titulo_original": titulo,
                # só um trecho curto do resumo do próprio feed
                "resumo_original": limpar_html(e.get("summary", ""))[:600],
                "link": link,
                "fonte": feed["fonte"],
                "categoria": feed["categoria"],
                "imagem": achar_imagem(e),
                "publicado_em": data_iso(e),
            }
        )
    return itens


def extrair_json(bruto: str) -> dict[str, dict]:
    bruto = re.sub(r"^```(?:json)?|```$", "", bruto.strip(), flags=re.M).strip()
    return {x["id"]: x for x in json.loads(bruto)}


async def chamar_gemini(material: list[dict]) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODELO}:generateContent"
    corpo = {
        "systemInstruction": {"parts": [{"text": PROMPT_SISTEMA}]},
        "contents": [
            {"role": "user", "parts": [{"text": json.dumps(material, ensure_ascii=False)}]}
        ],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    async with httpx.AsyncClient(timeout=180) as http:
        r = await http.post(url, json=corpo, headers={"x-goog-api-key": GEMINI_CHAVE})
        r.raise_for_status()
        partes = r.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in partes)


async def chamar_anthropic(material: list[dict]) -> str:
    resp = await cliente.messages.create(
        model=MODELO,
        max_tokens=3000,
        system=PROMPT_SISTEMA,
        messages=[{"role": "user", "content": json.dumps(material, ensure_ascii=False)}],
    )
    return "".join(b.text for b in resp.content if b.type == "text")


async def reescrever_lote(lote: list[dict]) -> dict[str, dict]:
    material = [
        {"id": n["id"], "titulo": n["titulo_original"], "resumo": n["resumo_original"]}
        for n in lote
    ]
    for espera in (30, 90, None):  # tenta até 3 vezes
        try:
            if PROVEDOR == "anthropic":
                bruto = await chamar_anthropic(material)
            else:
                bruto = await chamar_gemini(material)
            return extrair_json(bruto)
        except Exception as e:
            codigo = getattr(getattr(e, "response", None), "status_code", None)
            print(f"[{PROVEDOR}] falha ao reescrever lote: {type(e).__name__}: {e!r}")
            if codigo == 429:
                # mostra qual limite estourou (por minuto ou por dia)
                print(e.response.text[:600])
            timeout = "Timeout" in type(e).__name__
            if (codigo not in (429, 503) and not timeout) or espera is None:
                return {}
            await asyncio.sleep(espera)
    return {}


async def atualizar():
    global ultima_atualizacao
    if trava.locked():
        return
    async with trava:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; HypelistBot/1.0)"}
        async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers=headers) as http:
            listas = await asyncio.gather(*(ler_feed(http, f) for f in FEEDS))

        novas = [n for lista in listas for n in lista if n["id"] not in cache]
        novas.sort(key=lambda n: n["publicado_em"], reverse=True)
        # metade das vagas é dos animes, para os games não ocuparem tudo
        animes = [n for n in novas if n["categoria"] == "anime"]
        games = [n for n in novas if n["categoria"] != "anime"]
        metade = MAX_NOVAS_POR_CICLO // 2
        cota = max(metade, MAX_NOVAS_POR_CICLO - len(games))
        animes = animes[:cota]
        novas = animes + games[:MAX_NOVAS_POR_CICLO - len(animes)]

        for i in range(0, len(novas), TAMANHO_LOTE):
            lote = novas[i : i + TAMANHO_LOTE]
            reescritas = await reescrever_lote(lote)
            await asyncio.sleep(PAUSA_ENTRE_LOTES)
            for n in lote:
                r = reescritas.get(n["id"])
                if not r or not r.get("titulo") or not r.get("texto"):
                    continue  # sem reescrita válida, não publica (nunca expõe o original)
                cache[n["id"]] = {
                    "id": n["id"],
                    "titulo": r["titulo"],
                    "resumo": r.get("resumo", ""),
                    "texto": r["texto"],
                    "categoria": n["categoria"],
                    "fonte": n["fonte"],
                    "link": n["link"],
                    "imagem": n["imagem"],
                    "publicado_em": n["publicado_em"],
                }

        salvar_cache()
        ultima_atualizacao = datetime.now(timezone.utc).isoformat()
        print(f"[ok] {len(novas)} novas processadas; {len(cache)} no cache")


async def loop_atualizacao():
    while True:
        try:
            await atualizar()
        except Exception as e:
            print(f"[loop] erro: {e}")
        await asyncio.sleep(INTERVALO_MIN * 60)


# ----------------------------------------------------------------------------
# API
# ----------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    carregar_cache()
    tarefa = asyncio.create_task(loop_atualizacao())
    yield
    tarefa.cancel()


app = FastAPI(title="Hypelist - API de Notícias", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENS_PERMITIDAS,
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/noticias")
def listar_noticias(
    categoria: str = Query("todas", pattern="^(todas|games|hardware|anime)$"),
    limite: int = Query(12, ge=1, le=50),
    pagina: int = Query(1, ge=1),
):
    itens = sorted(cache.values(), key=lambda n: n["publicado_em"], reverse=True)
    if categoria != "todas":
        itens = [n for n in itens if n["categoria"] == categoria]
    inicio = (pagina - 1) * limite
    return {
        "total": len(itens),
        "pagina": pagina,
        "atualizado_em": ultima_atualizacao,
        "noticias": itens[inicio : inicio + limite],
    }


@app.post("/atualizar")
async def forcar_atualizacao(authorization: str = Header("")):
    token = os.getenv("ATUALIZAR_TOKEN", "")
    if not token or not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401, detail="Não autorizado")
    asyncio.create_task(atualizar())
    return {"status": "atualizando"}


@app.get("/saude")
def saude():
    return {"ok": True, "no_cache": len(cache), "atualizado_em": ultima_atualizacao}
