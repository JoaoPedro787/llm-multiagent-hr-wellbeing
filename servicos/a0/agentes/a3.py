"""Canal interno A0 → A3 (rotas /interno do A3), fora do monitor de tráfego.

Existe porque o tráfego entre agentes é gravado e visto por RH e Admin, e o resultado do teste não pode estar lá.
Quem chama: grafo/acompanhamento.py, entrega/acompanhamento.py, web/acompanhamento.py. Tabela: configuracao.agente (lê).
"""

from __future__ import annotations

import httpx

from . import cadastro, cliente


class A3Indisponivel(Exception):
    pass


class A3Recusou(Exception):
    """O A3 entendeu e recusou (link vencido, mudança de estado não permitida...)."""


def pedir(caminho: str, corpo: dict | None = None, metodo: str = "POST"):
    ag = cadastro.obter("A3")
    if not ag or not ag["host"] or ag["situacao"] != "APROVADO":
        raise A3Indisponivel("A3 não aprovado")
    verificar: bool | str = True
    if ag["esquema"] == "https":
        verificar = (ag["caminho_certificado"] or True) if ag["verificar_certificado"] else False
    try:
        with httpx.Client(timeout=8, verify=verificar, transport=cliente.transporte) as c:
            r = c.request(metodo, f"{cadastro.url_base(ag)}/interno{caminho}", json=corpo,
                          headers={"Authorization": f"Bearer {cadastro.token('A3')}"})
        if r.status_code in (404, 409, 410, 422):
            raise A3Recusou(str((r.json() or {}).get("erro") or "o A3 recusou o pedido"))
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise A3Indisponivel(exc.__class__.__name__) from None
