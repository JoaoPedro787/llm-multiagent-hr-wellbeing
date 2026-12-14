"""Proteção de dados nas trocas A0 ↔ A1 (fase 1: só observar; nada é escondido nem bloqueado).

Depois de cada troca, procura dados sensíveis em segundo plano: campos conhecidos por regra, texto livre pelo Presidio.
Se algo falhar, a conversa não percebe: fica registrada uma análise com FALHA, que aparece no Admin.
Quem chama: agentes/cliente.py e agentes/resultados.py (examinar), web/admin_protecao.py (o resto).
Tabelas: orquestracao.protecao_analise e protecao_ocorrencia (grava); tarefa_agente (lê). Nunca grava o valor encontrado.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections import Counter

import httpx

from . import bd, fundo

log = logging.getLogger("a0.protecao")
URL = os.environ.get("PRESIDIO_URL", "http://presidio:8300").rstrip("/")
AGENTES = ("A1",)
transporte: httpx.BaseTransport | None = None  # os testes trocam por um transporte falso

# Campos do contrato cujo conteúdo já se sabe qual é: o caminho termina assim → tipo.
CAMPOS = {"registro_inicial.nome": "NOME", "nome_no_documento": "NOME", "profissional.nome": "NOME_MEDICO", "profissional.numero": "REGISTRO_MEDICO",
          "clinica": "CLINICA", "cid": "CID", "codigo_cid": "CID", "arquivo.url": "DOCUMENTO", "arquivo.nome": "NOME_ARQUIVO"}
# Campos técnicos, sem texto de pessoas.
TECNICOS = re.compile(r"(^|\.)(id_\w+|protocolo|acao|origem|destino|tipo|status|estado_proposto|thread_id|data_hora|perfil|canal|mime|sha256|url|"
                      r"inicio|fim|data_emissao|dias|conselho|uf|modelo|codigo|em_resposta_a|nivel_detalhe|canais_sugeridos|agendar_para|"
                      r"situacao_validacao|campo|campos_corrigidos|prazo\w*|aberto_por|tipo_informado|\w+_informados?|decisao)$")
# O A1 precisa destes para validar o atestado; os demais poderiam deixar de ir.
NECESSARIOS = ("NOME_MEDICO", "REGISTRO_MEDICO", "CLINICA", "DOCUMENTO")
NOMES = {"CPF": "CPF", "RG": "RG", "PIS": "PIS", "TELEFONE": "Telefone", "EMAIL": "E-mail", "ENDERECO": "Endereço", "CID": "CID",
         "SAUDE": "Dado de saúde", "NOME": "Nome de pessoa", "NOME_MEDICO": "Nome do médico", "REGISTRO_MEDICO": "Registro do médico",
         "CLINICA": "Clínica", "DOCUMENTO": "Documento anexado", "NOME_ARQUIVO": "Nome do arquivo"}


class Indisponivel(Exception):
    pass


def _presidio(caminho: str, corpo: dict | None = None, tempo_s: float = 5):
    base = (os.environ.get("PRESIDIO_URL") or URL).rstrip("/")
    token = os.environ.get("PRESIDIO_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with httpx.Client(timeout=tempo_s, transport=transporte) as c:
            r = c.post(base + caminho, json=corpo, headers=headers) if corpo is not None else c.get(base + caminho, headers=headers)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise Indisponivel(exc.__class__.__name__) from None


def separar(obj, caminho: str = "") -> tuple[Counter, list[tuple[str, str]]]:
    """(campos conhecidos {(campo, tipo): n}, textos livres [(campo, texto)]). Índices de lista não entram no nome do campo."""
    campos: Counter = Counter()
    textos: list[tuple[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            # "arquivo.url" é técnico, mas marca que um documento foi anexado.
            c, t = separar(v, f"{caminho}.{k}" if caminho else str(k))
            campos += c
            textos += t
    elif isinstance(obj, list):
        for v in obj:
            c, t = separar(v, caminho)
            campos += c
            textos += t
    elif isinstance(obj, str) and obj.strip():
        tipo = next((t for fim, t in CAMPOS.items() if caminho == fim or caminho.endswith("." + fim)), None)
        if tipo:
            campos[(caminho, tipo)] += 1
        elif not TECNICOS.search(caminho):
            textos.append((caminho, obj))
    return campos, textos


def examinar(agente: str, acao: str, id_mensagem, direcao: str, envelope: dict | None) -> None:
    """Agenda a análise em segundo plano. Nunca atrasa nem derruba a conversa."""
    if agente in AGENTES and envelope and os.environ.get("PROTECAO_DADOS", "1") == "1":
        fundo.enviar(_analisar, agente, acao, str(id_mensagem), direcao, envelope)


def _analisar(agente: str, acao: str, id_mensagem: str, direcao: str, envelope: dict) -> None:
    inicio = time.monotonic()
    campos, textos = separar({k: v for k, v in envelope.items() if k not in ("contexto", "correlacao")})
    ocorrencias = Counter({(c, t, "CAMPO"): n for (c, t), n in campos.items()})
    situacao = "OK"
    if textos:
        try:
            for (campo, _), achado in zip(textos, _presidio("/detectar", {"textos": [t for _, t in textos][:200]}), strict=False):
                for tipo, n in achado.items():
                    ocorrencias[(campo, tipo, "TEXTO")] += n
        except Indisponivel as exc:
            situacao = "FALHA"
            log.warning("análise de proteção falhou: %s", exc)
    with bd.transacao() as con:
        ida = bd.valor("""INSERT INTO orquestracao.protecao_analise (id_mensagem, agente, acao, direcao, situacao, duracao_ms)
                          VALUES (CAST(:i AS uuid), :g, :a, :d, :s, :m) ON CONFLICT (id_mensagem, direcao) DO NOTHING RETURNING id_analise""",
                       con, i=id_mensagem, g=agente, a=acao, d=direcao, s=situacao, m=int((time.monotonic() - inicio) * 1000))
        if ida:
            for (campo, tipo, origem), n in ocorrencias.items():
                bd.executar("""INSERT INTO orquestracao.protecao_ocorrencia (id_analise, campo, tipo, origem, quantidade)
                               VALUES (:i, :c, :t, :o, :n)""", con, i=ida, c=campo[:120], t=tipo, o=origem, n=n)


# ------------------------------------------------------------------ painel do admin
def no_ar() -> bool:
    try:
        return bool(_presidio("/saude", tempo_s=2)["ok"])
    except Indisponivel:
        return False


def testar(texto: str) -> dict:
    """Mascara um texto colado pelo admin. Não grava nada."""
    return _presidio("/testar", {"texto": texto})


PERIODO = "a.analisada_em > now() - make_interval(days => :dias)"


def resumo(dias: int) -> dict:
    r = bd.linha(f"""SELECT count(*) AS trocas, count(*) FILTER (WHERE situacao = 'FALHA') AS falhas, max(analisada_em) AS ultima,
                     count(*) FILTER (WHERE EXISTS (SELECT 1 FROM orquestracao.protecao_ocorrencia o WHERE o.id_analise = a.id_analise)) AS com_dado,
                     min(analisada_em) AS primeira FROM orquestracao.protecao_analise a WHERE {PERIODO}""", dias=dias)
    # Troca que houve e não foi examinada (por exemplo, o A0 reiniciou no meio): conta desde a primeira análise.
    r["sem_analise"] = bd.valor("""SELECT count(*) FROM orquestracao.tarefa_agente t WHERE t.destino = ANY(:g)
        AND t.enviada_em > now() - make_interval(days => :dias) AND t.enviada_em < now() - interval '1 minute'
        AND t.enviada_em > (SELECT min(analisada_em) FROM orquestracao.protecao_analise)
        AND NOT EXISTS (SELECT 1 FROM orquestracao.protecao_analise a WHERE a.id_mensagem = t.id_mensagem AND a.direcao = 'ENVIO')""",
                                dias=dias, g=list(AGENTES))
    return r


def por_tipo(dias: int) -> list[dict]:
    linhas = bd.linhas(f"""SELECT tipo, sum(quantidade) FILTER (WHERE direcao = 'ENVIO') AS envio,
                           sum(quantidade) FILTER (WHERE direcao = 'RESPOSTA') AS resposta, sum(quantidade) AS total,
                           sum(quantidade) FILTER (WHERE origem = 'TEXTO') AS texto
                           FROM orquestracao.protecao_ocorrencia o JOIN orquestracao.protecao_analise a USING (id_analise)
                           WHERE {PERIODO} GROUP BY tipo ORDER BY total DESC""", dias=dias)
    for x in linhas:
        x["nome"], x["necessario"] = NOMES.get(x["tipo"], x["tipo"]), x["tipo"] in NECESSARIOS
    return linhas


def ocorrencias(dias: int, tipo: str = "", limite: int = 100) -> list[dict]:
    linhas = bd.linhas(f"""SELECT a.analisada_em, a.agente, a.acao, a.direcao, a.id_mensagem, o.campo, o.tipo, o.origem, o.quantidade
                           FROM orquestracao.protecao_ocorrencia o JOIN orquestracao.protecao_analise a USING (id_analise)
                           WHERE {PERIODO} AND (:t = '' OR o.tipo = :t) ORDER BY a.analisada_em DESC, o.id_ocorrencia DESC LIMIT :l""",
                       dias=dias, t=tipo, l=limite)
    for x in linhas:
        x["nome"], x["necessario"] = NOMES.get(x["tipo"], x["tipo"]), x["tipo"] in NECESSARIOS
    return linhas
