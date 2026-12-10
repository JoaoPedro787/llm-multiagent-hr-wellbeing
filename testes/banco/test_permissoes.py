"""Matriz de acesso dos papéis (seção 6.3): o que cada um pode e o que NÃO pode.

Usa UPDATE/INSERT com "WHERE false": o PostgreSQL confere o privilégio mesmo sem tocar linha,
então o teste não depende dos dados.
"""

import pytest

from .conftest import pode

# (papel, sql, esperado)
CASOS = [
    # ---- a0_orquestrador
    ("a0_orquestrador", "SELECT 1 FROM cadastro.colaborador LIMIT 1", True),
    ("a0_orquestrador", "SELECT 1 FROM afastamento.atestado LIMIT 1", True),
    ("a0_orquestrador", "SELECT 1 FROM relatorio.vw_casos_estado LIMIT 1", True),
    ("a0_orquestrador", "UPDATE cadastro.colaborador SET email = email, telefone = telefone, preferencia_aviso = preferencia_aviso, email_confirmado_em = email_confirmado_em WHERE false", True),
    ("a0_orquestrador", "UPDATE cadastro.colaborador SET nome = nome WHERE false", False),
    ("a0_orquestrador", "UPDATE cadastro.colaborador SET cpf = cpf WHERE false", False),
    ("a0_orquestrador", "UPDATE cadastro.colaborador SET id_setor = id_setor WHERE false", False),
    ("a0_orquestrador", "INSERT INTO cadastro.colaborador SELECT * FROM cadastro.colaborador WHERE false", False),
    ("a0_orquestrador", "UPDATE cadastro.usuario SET ativo = ativo WHERE false", True),
    ("a0_orquestrador", "INSERT INTO cadastro.profissional_saude SELECT * FROM cadastro.profissional_saude WHERE false", True),
    ("a0_orquestrador", "UPDATE cadastro.parametro_sistema SET valor = valor WHERE false", True),
    ("a0_orquestrador", "UPDATE cadastro.setor SET nome = nome WHERE false", False),
    ("a0_orquestrador", "INSERT INTO orquestracao.caso SELECT * FROM orquestracao.caso WHERE false", True),
    ("a0_orquestrador", "UPDATE configuracao.assunto SET nome = nome WHERE false", True),
    ("a0_orquestrador", "INSERT INTO orquestracao.caso_transicao SELECT * FROM orquestracao.caso_transicao WHERE false", True),
    ("a0_orquestrador", "UPDATE orquestracao.caso_transicao SET motivo = motivo WHERE false", False),
    ("a0_orquestrador", "DELETE FROM orquestracao.log_acesso WHERE false", False),
    ("a0_orquestrador", "DELETE FROM configuracao.historico WHERE false", False),
    ("a0_orquestrador", "INSERT INTO afastamento.atestado SELECT * FROM afastamento.atestado WHERE false", False),
    ("a0_orquestrador", "UPDATE bem_estar.lembrete SET texto = texto WHERE false", False),
    ("a0_orquestrador", "UPDATE apoio.alerta SET status = status WHERE false", False),
    ("a0_orquestrador", "CREATE TABLE langgraph.teste_permissao (x int)", True),
    ("a0_orquestrador", "CREATE TABLE orquestracao.teste_permissao (x int)", False),
    # ---- acompanhamento (A3): o resultado do teste é só do A3
    ("a3_apoio", "INSERT INTO apoio.a3_oferta_teste SELECT * FROM apoio.a3_oferta_teste WHERE false", True),
    ("a3_apoio", "DELETE FROM apoio.a3_transicao WHERE false", False),
    ("a0_orquestrador", "SELECT classificacao FROM apoio.a3_oferta_teste WHERE false", False),
    ("a0_orquestrador", "SELECT 1 FROM apoio.a3_consulta WHERE false", False),
    ("a1_recepcao", "SELECT 1 FROM apoio.a3_oferta_teste WHERE false", False),
    ("a2_bem_estar", "SELECT 1 FROM apoio.a3_oferta_teste WHERE false", False),
    ("a2_bem_estar", "SELECT 1 FROM apoio.a3_consulta WHERE false", False),
    # ---- a1_recepcao
    ("a1_recepcao", "INSERT INTO afastamento.atestado SELECT * FROM afastamento.atestado WHERE false", True),
    ("a1_recepcao", "UPDATE afastamento.atestado SET dias = dias WHERE false", True),
    ("a1_recepcao", "SELECT 1 FROM cadastro.colaborador LIMIT 1", True),
    ("a1_recepcao", "UPDATE cadastro.colaborador SET email = email WHERE false", False),
    ("a1_recepcao", "INSERT INTO apoio.alerta SELECT * FROM apoio.alerta WHERE false", False),
    ("a1_recepcao", "SELECT 1 FROM orquestracao.caso LIMIT 1", False),
    ("a1_recepcao", "UPDATE bem_estar.lembrete SET texto = texto WHERE false", False),
    # ---- a2_bem_estar
    ("a2_bem_estar", "INSERT INTO bem_estar.lembrete SELECT * FROM bem_estar.lembrete WHERE false", True),
    ("a2_bem_estar", "INSERT INTO apoio.solicitacao_epi SELECT * FROM apoio.solicitacao_epi WHERE false", True),
    ("a2_bem_estar", "UPDATE apoio.solicitacao_epi SET status = status WHERE false", False),
    ("a2_bem_estar", "INSERT INTO apoio.alerta SELECT * FROM apoio.alerta WHERE false", False),
    ("a2_bem_estar", "INSERT INTO afastamento.atestado SELECT * FROM afastamento.atestado WHERE false", False),
    ("a2_bem_estar", "SELECT 1 FROM orquestracao.caso LIMIT 1", False),
    # ---- a3_apoio
    ("a3_apoio", "INSERT INTO apoio.alerta SELECT * FROM apoio.alerta WHERE false", True),
    ("a3_apoio", "UPDATE apoio.solicitacao_epi SET status = status WHERE false", True),
    ("a3_apoio", "SELECT 1 FROM afastamento.atestado LIMIT 1", True),
    ("a3_apoio", "SELECT 1 FROM relatorio.vw_alertas_abertos LIMIT 1", True),
    ("a3_apoio", "UPDATE apoio.alerta_historico SET quem = quem WHERE false", False),
    ("a3_apoio", "INSERT INTO afastamento.atestado SELECT * FROM afastamento.atestado WHERE false", False),
    ("a3_apoio", "UPDATE bem_estar.lembrete SET texto = texto WHERE false", False),
    ("a3_apoio", "UPDATE cadastro.colaborador SET email = email WHERE false", False),
    # ---- rh_consulta
    ("rh_consulta", "SELECT 1 FROM relatorio.vw_absenteismo_mensal LIMIT 1", True),
    ("rh_consulta", "SELECT 1 FROM relatorio.vw_fila_validacao_rh LIMIT 1", True),
    ("rh_consulta", "SELECT 1 FROM cadastro.colaborador LIMIT 1", False),
    ("rh_consulta", "SELECT 1 FROM afastamento.atestado LIMIT 1", False),
    ("rh_consulta", "SELECT 1 FROM orquestracao.caso LIMIT 1", False),
    # ---- carga_dados
    ("carga_dados", "INSERT INTO cadastro.colaborador SELECT * FROM cadastro.colaborador WHERE false", True),
    ("carga_dados", "INSERT INTO orquestracao.caso SELECT * FROM orquestracao.caso WHERE false", True),
    ("carga_dados", "SELECT 1 FROM langgraph.teste_inexistente_qualquer", None),
    # ---- manutencao
    ("manutencao", "SELECT 1 FROM cadastro.colaborador LIMIT 1", True),
    ("manutencao", "SELECT 1 FROM public.migracao_aplicada LIMIT 1", True),
    ("manutencao", "DELETE FROM afastamento.atestado WHERE false", True),
]


@pytest.mark.parametrize("papel,sql,esperado", [c for c in CASOS if c[2] is not None])
def test_matriz_de_acesso(papel, sql, esperado):
    assert pode(papel, sql) is esperado, f"{papel}: esperado {'permitir' if esperado else 'recusar'}: {sql}"


def test_manutencao_pode_truncar():
    from sqlalchemy import text

    from .conftest import engine

    with engine("manutencao").connect() as con:
        tem = con.execute(text("SELECT has_table_privilege('afastamento.atestado', 'TRUNCATE')")).scalar()
    assert tem


def test_rh_consulta_tem_tempo_limite():
    from sqlalchemy import text

    from .conftest import engine

    with engine("rh_consulta").connect() as con:
        assert con.execute(text("SHOW statement_timeout")).scalar() == "5s"


def test_papeis_nao_sao_superusuarios():
    from sqlalchemy import text

    from .conftest import engine

    with engine().connect() as con:
        linhas = con.execute(text(
            "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = ANY(:p)"),
            {"p": ["a0_orquestrador", "a1_recepcao", "a2_bem_estar", "a3_apoio", "rh_consulta", "carga_dados", "manutencao"]},
        ).all()
    assert len(linhas) == 7
    assert not any(r.rolsuper or r.rolcreaterole or r.rolcreatedb for r in linhas)
