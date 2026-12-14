"""Rotas das páginas (HTMX) por perfil."""

import importlib

MODULOS = ["inicio", "funcionario", "mensagens", "rh_fila", "rh", "rh_chat", "dashboard", "admin", "admin_agentes", "acompanhamento", "admin_protecao",
           "atestado_teste"]


def rotas_registradas():
    for nome in MODULOS:
        yield importlib.import_module(f"{__name__}.{nome}").rotas
