"""Restaura os dados de demonstração (seção 10.12). Só com AMBIENTE=desenvolvimento.

1. pg_dump do banco com o papel `manutencao` (ou URL direta no modo gerenciado) para PASTA_BACKUPS.
2. Limpa os dados fictícios (mantém a configuração do painel) e grava de novo com o mesmo papel.
Quem chama: `make restaurar-demo` e a página "Restaurar dados de demonstração" do admin.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from sinergia_comum import tempo
from sinergia_comum.bd import criar_engine, url_psycopg
from sinergia_comum.config import carregar

log = logging.getLogger("db_init.restaurar")


def fazer_backup() -> Path | None:
    if os.environ.get("BACKUP_ANTES_RESTAURAR", "1") == "0":
        log.info("backup ignorado (BACKUP_ANTES_RESTAURAR=0)")
        return None
    if shutil.which("pg_dump") is None:
        log.warning("pg_dump não encontrado no ambiente; backup ignorado")
        return None
    cfg = carregar()
    pasta = Path(cfg.pasta_backups)
    try:
        pasta.mkdir(parents=True, exist_ok=True)
    except OSError:
        pasta = Path("/tmp/sinergia/backups")
        pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / f"sinergia_{tempo.agora().strftime('%Y%m%d_%H%M%S')}.dump"
    conn_url = url_psycopg("manutencao", direta=True)
    subprocess.run(
        ["pg_dump", conn_url, "-Fc", "--no-owner", "--no-privileges", "-f", str(arquivo)],
        check=True,
        capture_output=True,
    )
    return arquivo


def restaurar() -> dict:
    from dados_ficticios import semear

    cfg = carregar()
    if not cfg.desenvolvimento:
        raise PermissionError("Restauração só é permitida com AMBIENTE=desenvolvimento")
    backup = fazer_backup()
    if backup:
        log.info("backup gravado em %s", backup)
    engine = criar_engine("manutencao", direta=True)
    with engine.begin() as con:
        semear.limpar(con)
    engine.dispose()
    resumo = semear.executar("manutencao")
    return {"backup": str(backup) if backup else None, "plantados": resumo.get("plantados")}


if __name__ == "__main__":
    from sinergia_comum.logs import configurar

    configurar("db_init")
    print(restaurar())
    sys.exit(0)
