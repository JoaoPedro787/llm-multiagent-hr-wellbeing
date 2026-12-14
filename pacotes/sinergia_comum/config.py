"""Configuração lida das variáveis de ambiente.

Quem chama: todos os serviços. Não lê nem grava tabelas.
Os valores padrão servem só para desenvolvimento (senhas fáceis, ver README).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(nome: str, padrao: str = "") -> str:
    return os.environ.get(nome, padrao)


@dataclass(frozen=True)
class Config:
    ambiente: str = field(default_factory=lambda: _env("AMBIENTE", "desenvolvimento"))
    db_host: str = field(default_factory=lambda: _env("DB_HOST", "localhost"))
    db_porta: int = field(default_factory=lambda: int(_env("DB_PORTA", "5432")))
    db_nome: str = field(default_factory=lambda: _env("DB_NOME", "sinergia"))
    db_superusuario: str = field(default_factory=lambda: _env("POSTGRES_USER", "admin"))
    db_senha_superusuario: str = field(default_factory=lambda: _env("POSTGRES_PASSWORD", "1234"))
    # Senha dos papéis de banco (a0_orquestrador, carga_dados...). Só "1234" em desenvolvimento.
    senha_papeis: str = field(default_factory=lambda: _env("SENHA_PAPEIS", "1234"))
    chave_mestra: str = field(default_factory=lambda: _env("CHAVE_MESTRA", ""))
    segredo_sessao: str = field(default_factory=lambda: _env("SEGREDO_SESSAO", "dev-segredo-troque"))
    data_referencia: str = field(default_factory=lambda: _env("SINERGIA_DATA_REFERENCIA", ""))
    seed: int = field(default_factory=lambda: int(_env("SEED", "42")))
    groq_url_base: str = field(default_factory=lambda: _env("GROQ_URL_BASE", "https://api.groq.com/openai/v1"))
    groq_api_key: str = field(default_factory=lambda: _env("GROQ_API_KEY", ""))
    groq_modelo_rapido: str = field(default_factory=lambda: _env("GROQ_MODELO_RAPIDO", "openai/gpt-oss-20b"))
    groq_modelo_principal: str = field(
        default_factory=lambda: _env("GROQ_MODELO_PRINCIPAL", "openai/gpt-oss-120b")
    )
    llm_falso: bool = field(default_factory=lambda: _env("SINERGIA_LLM_FALSO", "0") == "1")
    codigo_registro_dev: str = field(default_factory=lambda: _env("CODIGO_REGISTRO_DEV", "dev-registro-1234"))
    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST", "localhost"))
    smtp_porta: int = field(default_factory=lambda: int(_env("SMTP_PORTA", "1025")))
    email_remetente: str = field(
        default_factory=lambda: _env("EMAIL_REMETENTE", "SinergIA <sinergia@horizonte.example>")
    )
    # Endereço pelo qual os agentes alcançam o A0 (links de arquivo).
    a0_url_interna: str = field(default_factory=lambda: _env("A0_URL_INTERNA", "http://a0:8000"))
    # Endereço que as pessoas usam no navegador (links nos e-mails).
    a0_url_publica: str = field(default_factory=lambda: _env("A0_URL_PUBLICA", "http://localhost:8000"))
    pasta_arquivos: str = field(default_factory=lambda: _env("PASTA_ARQUIVOS", "/dados/arquivos"))
    pasta_backups: str = field(default_factory=lambda: _env("PASTA_BACKUPS", "/dados/backups"))
    agendador_ativo: bool = field(default_factory=lambda: _env("AGENDADOR_ATIVO", "1") == "1")

    @property
    def desenvolvimento(self) -> bool:
        return self.ambiente == "desenvolvimento"

    @property
    def ferramentas_de_teste(self) -> bool:
        """Ferramentas que geram dados fictícios para teste (ex.: atestado de teste): só fora de produção."""
        return self.ambiente in ("desenvolvimento", "homologacao")


def carregar() -> Config:
    """Lê o ambiente a cada chamada (útil nos testes que mudam variáveis)."""
    return Config()
