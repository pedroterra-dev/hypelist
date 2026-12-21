import asyncio
import main

async def gerar():
    main.carregar_cache()
    await main.atualizar()

asyncio.run(gerar())