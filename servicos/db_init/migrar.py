"""Aplica as migrações SQL de db/migracoes em ordem e as permissões.

Cada arquivo aplicado fica em public.migracao_aplicada com o sha256. Se um arquivo já aplicado
for alterado depois, é erro (crie uma migração nova). Execução: `python -m db_init.migrar`.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from sinergia_comum.config import carregar
from sqlalchemy import Connection, text

RAIZ = Path(__file__).resolve().parents[2]
PASTA = RAIZ / "db" / "migracoes"
PERMISSOES = RAIZ / "db" / "permissoes.sql"
log = logging.getLogger("db_init.migrar")


class MigracaoAlterada(RuntimeError):
    pass


def _hash(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def _executar_arquivo(con: Connection, caminho: Path) -> None:
    executar_sql(con, caminho.read_text(encoding="utf-8"))


def executar_sql(con: Connection, sql: str) -> None:
    """Executa um script com vários comandos pelo cursor do psycopg, sem parâmetros
    (assim '%' no SQL não é tratado como marcador)."""
    with con.connection.driver_connection.cursor() as cur:
        cur.execute(sql.encode())


def aplicar(con: Connection, *, aplicar_permissoes: bool | None = None) -> list[str]:
    if aplicar_permissoes is None:
        aplicar_permissoes = not carregar().banco_gerenciado
    con.execute(text("""
        CREATE TABLE IF NOT EXISTS public.migracao_aplicada (
          arquivo text PRIMARY KEY, sha256 char(64) NOT NULL, aplicada_em timestamptz NOT NULL DEFAULT now())
    """))
    aplicadas = dict(con.execute(text("SELECT arquivo, sha256 FROM public.migracao_aplicada")).all())
    novas: list[str] = []
    for caminho in sorted(PASTA.glob("[0-9][0-9][0-9][0-9]_*.sql")):
        h = _hash(caminho)
        if caminho.name in aplicadas:
            if aplicadas[caminho.name].strip() != h:
                raise MigracaoAlterada(f"{caminho.name} foi alterada depois de aplicada; crie uma migração nova")
            continue
        log.info("aplicando %s", caminho.name)
        _executar_arquivo(con, caminho)
        con.execute(text("INSERT INTO public.migracao_aplicada (arquivo, sha256) VALUES (:a, :h)"),
                    {"a": caminho.name, "h": h})
        novas.append(caminho.name)
    if aplicar_permissoes:
        log.info("permissões: aplicando %s", PERMISSOES.name)
        _executar_arquivo(con, PERMISSOES)
    else:
        log.info("modo gerenciado: aplicação de %s ignorada", PERMISSOES.name)
    return novas


if __name__ == "__main__":
    from sinergia_comum.bd import criar_engine
    from sinergia_comum.logs import configurar

    from .papeis import criar_papeis

    configurar("db_init")
    cfg = carregar()
    with criar_engine(direta=True).begin() as con:
        if not cfg.banco_gerenciado:
            criar_papeis(con)
        print("aplicadas:", aplicar(con))
