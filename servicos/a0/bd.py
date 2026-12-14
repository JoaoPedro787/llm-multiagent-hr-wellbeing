"""Acesso ao banco pelo A0 (papel a0_orquestrador), com SQLAlchemy core.

Funções curtas para as rotas e serviços: `linhas`, `linha`, `valor`, `executar` e o contexto
`transacao()` quando várias escritas precisam ir juntas.
"""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache

from sinergia_comum.bd import criar_engine
from sinergia_comum.config import carregar
from sinergia_observabilidade import rastreado
from sqlalchemy import Connection, Engine, text


@lru_cache(maxsize=1)
def engine() -> Engine:
    cfg = carregar()
    return criar_engine("a0_orquestrador", pool_size=cfg.db_pool_size, max_overflow=cfg.db_max_overflow)


@contextmanager
def transacao():
    with engine().begin() as con:
        yield con


@rastreado("A0 · PostgreSQL consulta", metrica=None, somente_em_trace=True)
def linhas(sql: str, con: Connection | None = None, **p) -> list[dict]:
    if con is not None:
        return [dict(r._mapping) for r in con.execute(text(sql), p)]
    # begin(): também serve para INSERT/UPDATE ... RETURNING (confirma no fim)
    with engine().begin() as c:
        return [dict(r._mapping) for r in c.execute(text(sql), p)]


def linha(sql: str, con: Connection | None = None, **p) -> dict | None:
    r = linhas(sql, con, **p)
    return r[0] if r else None


def valor(sql: str, con: Connection | None = None, **p):
    r = linha(sql, con, **p)
    return next(iter(r.values())) if r else None


@rastreado("A0 · PostgreSQL execução", metrica=None, somente_em_trace=True)
def executar(sql: str, con: Connection | None = None, **p) -> int:
    if con is not None:
        return con.execute(text(sql), p).rowcount
    with engine().begin() as c:
        return c.execute(text(sql), p).rowcount
