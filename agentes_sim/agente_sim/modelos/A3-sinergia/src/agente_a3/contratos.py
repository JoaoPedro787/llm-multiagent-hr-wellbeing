"""Contratos A0 ↔ A3 (Pydantic). Viajam no payload da ação `a3.acompanhar` do envelope sinergia/1.

A resposta nunca traz a classificação do teste: o A0 registra todo RESULTADO no monitor de tráfego.
O resultado vai por outro canal (POST /interno/ofertas/{id}/resultado), que o A0 não grava.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

Intencao = Literal["estresse_relatado", "teste_preenchido", "retorno_previsto", "retorno_confirmado", "confirmacao_recebimento",
                   "solicitacao_apoio", "pedido_psicologo", "recusa_consulta"]
Motivo = Literal["sobrecarga", "organizacao_trabalho", "saude", "retorno_afastamento", "outro"]
Classificacao = Literal["associado_estresse", "nao_associado_estresse", "indisponivel"]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dados(_Base):
    data_prevista: date | None = None
    data_confirmada: date | None = None
    id_comunicacao: int | None = None
    motivo_apoio: Motivo | None = None
    id_oferta: int | None = None
    confirmado: bool = False  # a pessoa clicou em "Sim" (data de retorno ou pedido de contato)


class Requisicao(_Base):
    id_evento: UUID
    intencao: Intencao
    id_colaborador: int = Field(gt=0)
    id_conversa: int = Field(gt=0)
    ocorrido_em: AwareDatetime
    dados: Dados = Field(default_factory=Dados)


class Opcao(_Base):
    rotulo: str
    botao: str


class Acao(_Base):
    tipo: Literal["abrir_formulario", "mostrar_resultado", "informar_consulta", "pedir_confirmacao", "escolher_comunicacao",
                  "confirmar_contato", "informar_status"]
    modelo_mensagem: str | None = None
    texto: str | None = None
    rotulo: str | None = None
    url: str | None = None  # caminho no A0, que confere a sessão e gera o link com token na hora
    id_oferta: int | None = None
    opcoes: list[Opcao] = Field(default_factory=list)


class Resposta(_Base):
    status: Literal["registrado", "ja_registrado", "precisa_confirmacao", "aguardando_teste", "resultado_disponivel",
                    "indisponivel", "erro_validacao"]
    acoes: list[Acao] = Field(default_factory=list)
    estado_registrado: dict = Field(default_factory=dict)


# ---- rotas internas
class PedidoColaborador(_Base):
    id_colaborador: int


class Token(_Base):
    token: str = Field(max_length=600)


class Conclusao(Token):
    classificacao: Classificacao


class EstadoComunicacao(_Base):
    estado: Literal["enviado", "falha_envio", "entregue"]
    motivo: str | None = Field(None, max_length=300)
    pode_repetir: bool = False


class NovoEstado(_Base):
    estado: str
    quem: str = Field(max_length=80)
    data_hora: datetime | None = None
