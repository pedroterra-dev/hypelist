import json
import re
from consoles import NEXT_RX, PSN_URL_PADRAO, _pedir

html = _pedir(PSN_URL_PADRAO)
print("tamanho:", len(html))
achado = NEXT_RX.search(html)
print("tem __NEXT_DATA__:", bool(achado))
texto = achado.group(1) if achado else html
for tipo in ("Product:", "Concept:", "basePrice", "discountedPrice", "categoryGridRetrieve"):
    print(tipo, texto.count(tipo))
print("tipos:", sorted(set(re.findall(r'"__typename":\s*"(\w+)"', texto)))[:30])