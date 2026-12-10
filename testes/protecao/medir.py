"""Mede o detector nas frases fictícias. Roda no contêiner: ver `make medir-protecao`."""

import collections
import json
import sys

from protecao.detectores import detectar, mascarar

for caminho in sys.argv[1:]:
    certos, perdidos, a_mais = collections.Counter(), collections.Counter(), collections.Counter()
    for frase, esperado in json.load(open(caminho)):
        achados = detectar(frase)
        tipos, esperado = {a["tipo"] for a in achados}, set(esperado)
        certos.update(tipos & esperado)
        perdidos.update(esperado - tipos)
        a_mais.update(tipos - esperado)
        if tipos != esperado:
            print("  diferente:", frase, "| esperado", sorted(esperado), "|", mascarar(frase, achados))
    total = sum(certos.values()) + sum(perdidos.values())
    print(f"{caminho.rsplit('/', 1)[-1]}: achou {sum(certos.values())} de {total}; alarmes falsos {sum(a_mais.values())}; perdidos {dict(perdidos)}")
