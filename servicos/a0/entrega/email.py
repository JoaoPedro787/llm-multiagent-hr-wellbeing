"""Envio de e-mail por SMTP (Mailpit local ou SMTP com TLS/autenticação) ou modo log (sem servidor SMTP)."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from email.utils import make_msgid

from sinergia_comum.config import carregar

from .. import bd

log = logging.getLogger("a0.email")


def config_smtp() -> dict:
    cfg = carregar()
    p = bd.valor("SELECT parametros FROM configuracao.integracao WHERE nome = 'smtp' AND ativo") or {}
    return {
        "modo": str(p.get("modo") or cfg.smtp_modo).lower(),
        "host": p.get("host") or cfg.smtp_host,
        "porta": int(p.get("porta") or cfg.smtp_porta),
        "remetente": p.get("remetente") or cfg.email_remetente,
        "usuario": p.get("usuario") or cfg.smtp_usuario,
        "senha": p.get("senha") or cfg.smtp_senha,
        "tls": bool(p["tls"]) if "tls" in p else cfg.smtp_tls,
    }


def _conectar(c: dict, timeout: int) -> smtplib.SMTP:
    s = smtplib.SMTP(c["host"], c["porta"], timeout=timeout)
    if c["tls"]:
        s.starttls()
    if c["usuario"]:
        s.login(c["usuario"], c["senha"])
    return s


def enviar(para: str, assunto: str, texto: str, html: str | None = None) -> str:
    c = config_smtp()
    msg_id = make_msgid(domain="sinergia.horizonte.example")
    if c["modo"] == "log":
        log.info("SMTP em modo log: mensagem registrada (%s)", msg_id)
        return msg_id
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = c["remetente"], para, assunto
    msg["Message-ID"] = msg_id
    msg.set_content(texto)
    if html:
        msg.add_alternative(html, subtype="html")
    with _conectar(c, timeout=10) as s:
        s.send_message(msg)
    return msg["Message-ID"]


def testar() -> tuple[bool, str]:
    c = config_smtp()
    if c["modo"] == "log":
        return True, "SMTP em modo log (sem envio externo)"
    try:
        with _conectar(c, timeout=5) as s:
            s.noop()
        return True, f"SMTP ok em {c['host']}:{c['porta']}"
    except (OSError, smtplib.SMTPException) as exc:
        return False, f"SMTP indisponível em {c['host']}:{c['porta']}: {exc}"
