import asyncio
import json
import sys

import main


async def gerar():
    if main.CACHE_ARQUIVO.exists():
        json.loads(main.CACHE_ARQUIVO.read_text(encoding="utf-8"))   # arquivo corrompido: para com erro
    main.carregar_cache()
    await main.atualizar()
    if not main.cache:
        sys.exit("Nenhuma notícia para publicar; o que está no ar foi mantido.")


asyncio.run(gerar())
