-- 0012 — Adaptações para deploy web (agentes embutidos/proxy e data de referência em banco gerenciado).

ALTER TABLE configuracao.agente ADD COLUMN IF NOT EXISTS prefixo text NOT NULL DEFAULT '';
COMMENT ON COLUMN configuracao.agente.prefixo IS 'Prefixo de caminho opcional (ex.: /_agentes/a1) para agentes embutidos ou atrás de proxy.';

DO $$
DECLARE
  con_nome text;
BEGIN
  FOR con_nome IN
    SELECT c.conname
    FROM pg_constraint c
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
    WHERE c.conrelid = 'configuracao.agente'::regclass
      AND c.contype = 'c'
      AND a.attname = 'modo'
  LOOP
    EXECUTE format('ALTER TABLE configuracao.agente DROP CONSTRAINT %I', con_nome);
  END LOOP;
  ALTER TABLE configuracao.agente
    ADD CONSTRAINT agente_modo_check CHECK (modo IN ('DOCKER_LOCAL', 'REDE', 'EMBUTIDO'));
END $$;

DROP VIEW IF EXISTS configuracao.vw_agente;
CREATE VIEW configuracao.vw_agente AS
  SELECT a.*, (a.ultimo_sinal IS NOT NULL AND a.ultimo_sinal > now() - interval '150 seconds') AS online
  FROM configuracao.agente a;
COMMENT ON VIEW configuracao.vw_agente IS 'Agentes com a coluna calculada online.';

-- Em bancos gerenciados (Supabase/Neon), ALTER DATABASE ... SET pode ser bloqueado: usa parametro_sistema como fallback.
CREATE OR REPLACE FUNCTION public.hoje_sistema() RETURNS date
LANGUAGE sql STABLE AS $$
  SELECT COALESCE(
    NULLIF(current_setting('sinergia.hoje', true), '')::date,
    (SELECT NULLIF(valor, '')::date FROM cadastro.parametro_sistema WHERE chave = 'data_referencia' LIMIT 1),
    (now() AT TIME ZONE 'America/Sao_Paulo')::date
  )
$$;
COMMENT ON FUNCTION public.hoje_sistema() IS 'Data de referência do sistema (GUC, parametro_sistema ou data atual em America/Sao_Paulo).';
