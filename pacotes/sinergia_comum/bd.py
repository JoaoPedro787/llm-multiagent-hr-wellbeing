"""Conexão com o PostgreSQL usando o papel de cada serviço ou URL gerenciada (Supabase/Neon).

No modo local (`DB_MODO=papeis`), cada serviço conecta só com o seu papel (`a0_orquestrador`,
`carga_dados`, `manutencao`, etc.). No modo gerenciado (`DB_MODO=gerenciado` ou `DATABASE_URL`
definida), usa a URL gerenciada com normalização de driver/SSL e suporte opcional a `DATABASE_URL_DIRETA`
e overrides por papel (`DATABASE_URL_<PAPEL>`).
"""

from __future__ import annotations

import os
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from sqlalchemy import Engine, create_engine

from .config import carregar

_HOSTS_LOCAIS = {"localhost", "127.0.0.1", "::1", "db", "postgres", ""}
_ALIASES_PAPEL = {
    "a0_orquestrador": "DATABASE_URL_A0",
    "a1_recepcao": "DATABASE_URL_A1",
    "a2_bem_estar": "DATABASE_URL_A2",
    "a3_apoio": "DATABASE_URL_A3",
}


def _url_por_papel(papel: str | None) -> str:
    if not papel:
        return ""
    env_especifica = os.environ.get(f"DATABASE_URL_{papel.upper()}", "").strip()
    if env_especifica:
        return env_especifica
    alias = _ALIASES_PAPEL.get(papel)
    return os.environ.get(alias, "").strip() if alias else ""


def _normalizar_url(bruta: str, *, driver: str, sslmode: str) -> str:
    url_limpa = bruta.strip()
    for prefixo in ("postgresql+psycopg://", "postgresql://", "postgres://"):
        if url_limpa.startswith(prefixo):
            url_limpa = f"{driver}://{url_limpa[len(prefixo):]}"
            break
    partes = urlsplit(url_limpa)
    query = dict(parse_qsl(partes.query, keep_blank_values=True))
    if "sslmode" not in query:
        host = (partes.hostname or "").lower()
        modo_ssl = sslmode.strip() or ("require" if host not in _HOSTS_LOCAIS else "")
        if modo_ssl:
            query["sslmode"] = modo_ssl
    nova_query = urlencode(query)
    return urlunsplit((partes.scheme, partes.netloc, partes.path, nova_query, partes.fragment))


def url(
    papel: str | None = None,
    senha: str | None = None,
    driver: str = "postgresql+psycopg",
    *,
    direta: bool = False,
) -> str:
    cfg = carregar()
    if cfg.banco_gerenciado:
        bruta = _url_por_papel(papel) or (cfg.database_url_direta if direta else "") or cfg.database_url
        if not bruta:
            raise ValueError("DB_MODO=gerenciado requer DATABASE_URL (ou DATABASE_URL_DIRETA) configurada.")
        return _normalizar_url(bruta, driver=driver, sslmode=cfg.db_sslmode)
    if papel is None:
        papel, senha = cfg.db_superusuario, cfg.db_senha_superusuario
    elif senha is None:
        senha = cfg.senha_papeis
    return f"{driver}://{quote(papel)}:{quote(senha)}@{cfg.db_host}:{cfg.db_porta}/{cfg.db_nome}"


def url_psycopg(papel: str | None = None, senha: str | None = None, *, direta: bool = False) -> str:
    """URL no formato aceito pelo psycopg puro (usado pelo checkpoint do LangGraph e pg_dump)."""
    return url(papel, senha, driver="postgresql", direta=direta)


def criar_engine(papel: str | None = None, *, direta: bool = False, **kw) -> Engine:
    cfg = carregar()
    kw.setdefault("pool_pre_ping", True)
    kw.setdefault("future", True)
    if cfg.banco_gerenciado and not direta:
        # Poolers em Transaction Mode (Supabase :6543, Neon Pooler) não mantêm prepared statements entre transações.
        connect_args = dict(kw.get("connect_args") or {})
        connect_args.setdefault("prepare_threshold", None)
        kw["connect_args"] = connect_args
    return create_engine(url(papel, direta=direta), **kw)
