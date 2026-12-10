"""Acesso do A3 ao PostgreSQL, só com o papel a3_apoio. SQL via SQLAlchemy core."""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache

from sinergia_comum.bd import criar_engine
from sqlalchemy import Connection, Engine, text


@lru_cache(maxsize=1)
def engine() -> Engine:
    return criar_engine("a3_apoio", pool_size=5, max_overflow=10, hide_parameters=True)


@contextmanager
def transacao():
    with engine().begin() as con:
        yield con


@contextmanager
def do_colaborador(id_colaborador: int):
    """Transação com trava por colaborador: pedidos simultâneos da mesma pessoa entram em fila."""
    with engine().begin() as con:
        con.execute(text("SELECT pg_advisory_xact_lock(3103, :c)"), {"c": id_colaborador})
        yield con


def linhas(con: Connection, sql: str, **p) -> list[dict]:
    return [dict(r._mapping) for r in con.execute(text(sql), p)]


def linha(con: Connection, sql: str, **p) -> dict | None:
    r = linhas(con, sql, **p)
    return r[0] if r else None


def executar(con: Connection, sql: str, **p) -> int:
    return con.execute(text(sql), p).rowcount


def transicao(con: Connection, entidade: str, ident: int, de: str | None, para: str, quem: str) -> None:
    executar(con, """INSERT INTO apoio.a3_transicao (entidade, id_entidade, de, para, quem) VALUES (:e, :i, :d, :p, :q)""",
             e=entidade, i=ident, d=de, p=para, q=quem)
