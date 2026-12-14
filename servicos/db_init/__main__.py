"""db-init: papéis → migrações → permissões → data de referência → dados fictícios.

Idempotente: pode rodar várias vezes. Termina com código 0 e a mensagem "carga concluída".
Compatível com PostgreSQL local (papéis) e gerenciado (Supabase/Neon).
"""

from __future__ import annotations

import os
import sys
import time

from sinergia_comum.bd import criar_engine
from sinergia_comum.config import carregar
from sinergia_comum.logs import configurar
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

from . import migrar, papeis

log = configurar("db_init")


def esperar_banco(engine, tentativas: int = 30) -> None:
    for i in range(tentativas):
        try:
            with engine.connect() as con:
                con.execute(text("SELECT 1"))
            return
        except OperationalError:
            log.info("esperando o banco (%s/%s)...", i + 1, tentativas)
            time.sleep(2)
    raise SystemExit("banco indisponível")


def _salvar_data_parametro(con, data_ref: str) -> None:
    con.execute(
        text("""
            INSERT INTO cadastro.parametro_sistema (chave, valor, tipo, grupo, descricao, atualizado_por)
            VALUES ('data_referencia', :v, 'TEXTO', 'sistema',
                    'Data de referência opcional (AAAA-MM-DD) para bancos gerenciados.', 'db_init')
            ON CONFLICT (chave) DO UPDATE SET valor = EXCLUDED.valor, atualizado_por = 'db_init'
        """),
        {"v": data_ref},
    )


def definir_data_referencia(con) -> None:
    """Grava SINERGIA_DATA_REFERENCIA no banco (GUC sinergia.hoje ou parametro_sistema)."""
    cfg = carregar()
    if cfg.banco_gerenciado:
        _salvar_data_parametro(con, cfg.data_referencia or "")
        return
    nome = con.execute(text("SELECT current_database()")).scalar()
    try:
        if cfg.data_referencia:
            valor = con.execute(text("SELECT quote_literal(:v)"), {"v": cfg.data_referencia}).scalar()
            con.exec_driver_sql(f'ALTER DATABASE "{nome}" SET sinergia.hoje = {valor}')
        else:
            con.exec_driver_sql(f'ALTER DATABASE "{nome}" RESET sinergia.hoje')
    except DBAPIError as exc:
        log.warning("ALTER DATABASE indisponível (%s); usando parametro_sistema", exc.__class__.__name__)
        _salvar_data_parametro(con, cfg.data_referencia or "")


def main() -> int:
    cfg = carregar()
    super_engine = criar_engine(direta=True)
    esperar_banco(super_engine)
    with super_engine.begin() as con:
        if cfg.banco_gerenciado:
            log.info("modo gerenciado: criação de papéis ignorada")
        else:
            papeis.criar_papeis(con)
        novas = migrar.aplicar(con)
        definir_data_referencia(con)
    log.info("migrações novas: %s", novas or "nenhuma")

    padrao_semear = "0" if cfg.ambiente == "producao" else "1"
    deve_semear = os.environ.get("SEMEAR_DEMO", padrao_semear) == "1"
    if deve_semear:
        from dados_ficticios import semear

        semear.executar()
    else:
        from dados_ficticios import configuracao_inicial

        with super_engine.begin() as con:
            novos = configuracao_inicial.aplicar(con)
            log.info("configuração inicial (sem demo) — linhas novas: %s",
                     {k: v for k, v in novos.items() if v} or "nenhuma")
    log.info("carga concluída")
    return 0


if __name__ == "__main__":
    sys.exit(main())
