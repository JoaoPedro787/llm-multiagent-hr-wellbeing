-- Permissões dos papéis (seção 6.3). Reaplicado inteiro pelo db-init a cada execução:
-- primeiro revoga tudo, depois concede, para que este arquivo seja a fonte única da verdade.
-- Os papéis são criados antes por db_init/papeis.py (com as senhas do .env).

DO $$
DECLARE
  papel text;
  esquema text;
BEGIN
  FOREACH papel IN ARRAY ARRAY['a0_orquestrador', 'a1_recepcao', 'a2_bem_estar', 'a3_apoio', 'rh_consulta', 'carga_dados', 'manutencao'] LOOP
    FOREACH esquema IN ARRAY ARRAY['public', 'cadastro', 'afastamento', 'bem_estar', 'apoio', 'orquestracao', 'configuracao', 'relatorio', 'langgraph'] LOOP
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM %I', esquema, papel);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA %I FROM %I', esquema, papel);
      EXECUTE format('REVOKE ALL ON SCHEMA %I FROM %I', esquema, papel);
    END LOOP;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), papel);
  END LOOP;
END $$;

DO $$ BEGIN EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()); END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- ============ a0_orquestrador ============
GRANT USAGE ON SCHEMA cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao, relatorio TO a0_orquestrador;
GRANT SELECT ON ALL TABLES IN SCHEMA cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao, relatorio TO a0_orquestrador;
REVOKE SELECT ON afastamento.resultado_a1 FROM a0_orquestrador;
-- A3 Acompanhamento: dados individuais (inclusive a classificação do teste) só pela API do A3.
REVOKE SELECT ON apoio.a3_evento, apoio.a3_oferta_teste, apoio.a3_retorno, apoio.a3_consulta, apoio.a3_contato,
  apoio.a3_comunicacao, apoio.a3_notificacao, apoio.a3_transicao FROM a0_orquestrador;
GRANT INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA orquestracao, configuracao TO a0_orquestrador;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA orquestracao, configuracao, cadastro TO a0_orquestrador;
-- Tabelas só inserção: além do trigger, sem UPDATE/DELETE.
REVOKE UPDATE, DELETE ON orquestracao.caso_transicao, orquestracao.log_acesso, configuracao.historico FROM a0_orquestrador;
GRANT INSERT, UPDATE, DELETE ON cadastro.usuario, cadastro.usuario_setor, cadastro.profissional_saude,
  cadastro.clinica, cadastro.parametro_sistema TO a0_orquestrador;
-- Só as colunas de contato do colaborador (GRANT por coluna).
GRANT UPDATE (email, email_confirmado_em, telefone, preferencia_aviso) ON cadastro.colaborador TO a0_orquestrador;
-- Checkpoints do LangGraph: o A0 cria e mantém as próprias tabelas.
GRANT USAGE, CREATE ON SCHEMA langgraph TO a0_orquestrador;
GRANT ALL ON ALL TABLES IN SCHEMA langgraph TO a0_orquestrador;
GRANT ALL ON ALL SEQUENCES IN SCHEMA langgraph TO a0_orquestrador;
GRANT SELECT ON public.migracao_aplicada TO a0_orquestrador;
-- Tabelas que o A0 criar depois no langgraph também ficam acessíveis à manutenção (restauração).
ALTER DEFAULT PRIVILEGES FOR ROLE a0_orquestrador IN SCHEMA langgraph GRANT ALL ON TABLES TO manutencao;
ALTER DEFAULT PRIVILEGES FOR ROLE a0_orquestrador IN SCHEMA langgraph GRANT ALL ON SEQUENCES TO manutencao;

-- ============ a1_recepcao (agente real, futuro) ============
GRANT USAGE ON SCHEMA cadastro, afastamento TO a1_recepcao;
GRANT SELECT ON ALL TABLES IN SCHEMA cadastro TO a1_recepcao;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA afastamento TO a1_recepcao;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA afastamento TO a1_recepcao;

-- ============ a2_bem_estar (agente real, futuro) ============
GRANT USAGE ON SCHEMA cadastro, bem_estar, apoio TO a2_bem_estar;
GRANT SELECT ON ALL TABLES IN SCHEMA cadastro TO a2_bem_estar;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA bem_estar TO a2_bem_estar;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA bem_estar TO a2_bem_estar;
GRANT SELECT, INSERT ON apoio.solicitacao_epi TO a2_bem_estar;
GRANT USAGE, SELECT ON SEQUENCE apoio.solicitacao_epi_id_solicitacao_seq TO a2_bem_estar;

-- ============ a3_apoio (agente real, futuro) ============
GRANT USAGE ON SCHEMA cadastro, afastamento, bem_estar, apoio, relatorio TO a3_apoio;
GRANT SELECT ON ALL TABLES IN SCHEMA cadastro, afastamento, bem_estar, relatorio TO a3_apoio;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA apoio TO a3_apoio;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA apoio TO a3_apoio;
REVOKE UPDATE, DELETE ON apoio.alerta_historico, apoio.a3_transicao FROM a3_apoio;

-- ============ rh_consulta (chat de dados do RH) ============
GRANT USAGE ON SCHEMA relatorio TO rh_consulta;
GRANT SELECT ON ALL TABLES IN SCHEMA relatorio TO rh_consulta;

-- ============ carga_dados (db-init) ============
GRANT USAGE ON SCHEMA cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao TO carga_dados;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao TO carga_dados;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao TO carga_dados;

-- ============ manutencao (restaurar dados de demonstração) ============
GRANT USAGE ON SCHEMA public, cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao, relatorio, langgraph TO manutencao;
GRANT SELECT ON ALL TABLES IN SCHEMA public, cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao, relatorio, langgraph TO manutencao;
GRANT SELECT, USAGE, UPDATE ON ALL SEQUENCES IN SCHEMA public, cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao, langgraph TO manutencao;
GRANT INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA cadastro, afastamento, bem_estar, apoio, orquestracao, configuracao, langgraph TO manutencao;
