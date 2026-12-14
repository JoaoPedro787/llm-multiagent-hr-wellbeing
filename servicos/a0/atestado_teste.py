"""Atestado FICTÍCIO em PDF para testar o envio, o OCR e o processamento pelo A1 (só desenvolvimento e homologação).

Quem chama: web/atestado_teste.py. Lê cadastro.colaborador (só o nome, pelo id da sessão); não grava nada.
O PDF não é enviado a lugar nenhum: a pessoa baixa e, se quiser, envia pelo fluxo normal (chat ou "Registrar ausência").

Proteções do documento: carimbo "DOCUMENTO SEM VALIDADE — PARA TESTE" no topo, no rodapé e na margem de todas as
páginas (fora da área dos campos); emissor e assinatura textual declaradamente fictícios; sem conselho profissional,
sem número de registro, sem logotipo e sem imagem de assinatura; sem doença nem CID (o motivo é um cenário de teste).
Rótulos e frases seguem o que o extrator do A1 reconhece: "paciente <Nome>,", "N (extenso) dias", período
"dd/mm/aaaa a dd/mm/aaaa" e data de emissão por extenso ("09 de dezembro de 2026").
O PDF é escrito à mão (PDF 1.4, fontes padrão Helvetica com WinAnsiEncoding): sem dependência nova.
"""

from __future__ import annotations

import secrets
import textwrap
from dataclasses import dataclass
from datetime import date

from sinergia_comum import tempo
from sinergia_comum.config import carregar

from . import bd

CARIMBO = "DOCUMENTO SEM VALIDADE — PARA TESTE"
EMISSOR = "CLÍNICA FICTÍCIA DE TESTES SINERGIA"
ASSINATURA = "Assinatura fictícia — Profissional de Teste SinergIA (sem registro profissional)"
CIDADE = "São Paulo - SP"
NOME_ARQUIVO = "atestado-teste.pdf"
# Cenários de teste, sem doença (a regra do projeto: nunca pedir nem mostrar doença ou CID).
MOTIVOS = ("consulta de rotina (cenário de teste)", "realização de exames (cenário de teste)",
           "repouso após procedimento ambulatorial simples (cenário de teste)", "retorno para avaliação (cenário de teste)")
DIAS_MAXIMO = 365
DISTANCIA_MAXIMA_DIAS = 400  # mesma regra do formulário "Registrar ausência"
MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
EXTENSO = ("zero", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze", "doze", "treze", "catorze",
           "quinze", "dezesseis", "dezessete", "dezoito", "dezenove", "vinte")


def habilitado() -> bool:
    """A ferramenta existe só em desenvolvimento e homologação (variável AMBIENTE do .env)."""
    return carregar().ferramentas_de_teste


class DatasInvalidas(ValueError):
    """Mensagem para a pessoa, já em português."""


@dataclass(frozen=True)
class Periodo:
    inicio: date
    fim: date

    @property
    def dias(self) -> int:
        return (self.fim - self.inicio).days + 1


def validar_periodo(inicio: str, fim: str, hoje: date | None = None) -> Periodo:
    """Regras no servidor (o navegador só ajuda): datas válidas, fim ≥ início, até 365 dias e perto de hoje."""
    hoje = hoje or tempo.hoje()
    try:
        d_inicio, d_fim = date.fromisoformat((inicio or "").strip()), date.fromisoformat((fim or "").strip())
    except ValueError:
        raise DatasInvalidas("Informe a data de início e a de fim do afastamento.") from None
    if d_fim < d_inicio:
        raise DatasInvalidas("A data de fim não pode ser anterior à de início.")
    p = Periodo(d_inicio, d_fim)
    if p.dias > DIAS_MAXIMO:
        raise DatasInvalidas(f"O afastamento pode ter no máximo {DIAS_MAXIMO} dias.")
    if abs((d_inicio - hoje).days) > DISTANCIA_MAXIMA_DIAS:
        raise DatasInvalidas("A data de início está muito longe de hoje. Confira o ano.")
    return p


def dados_da_sessao(id_colaborador: int) -> dict:
    """Só o necessário para o teste: o nome do colaborador da sessão (nunca um id vindo do formulário)."""
    c = bd.linha("SELECT nome FROM cadastro.colaborador WHERE id_colaborador = :c", c=id_colaborador)
    if not c:
        raise LookupError("colaborador da sessão não encontrado")
    return {"nome": c["nome"]}


def data_br(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def data_extenso(d: date) -> str:
    return f"{d.day:02d} de {MESES[d.month - 1]} de {d.year}"


def dias_texto(n: int) -> str:
    return f"{n} ({EXTENSO[n]}) {'dia' if n == 1 else 'dias'}" if n < len(EXTENSO) else f"{n} dias"


def linhas_do_documento(nome: str, p: Periodo, motivo: str) -> dict:
    """O texto do atestado, separado do desenho (os testes conferem o texto)."""
    junto = f"paciente {nome},".replace(" ", "\u00a0")  # não quebra a linha entre "paciente" e o nome (o extrator lê os dois juntos)
    corpo = (f"Atesto, para fins exclusivos de teste do sistema SinergIA, que a {junto} necessita de "
             f"{dias_texto(p.dias)} de afastamento de suas atividades laborais, no período de "
             f"{data_br(p.inicio)} a {data_br(p.fim)}.")
    return {"corpo": [linha.replace("\u00a0", " ") for linha in textwrap.wrap(corpo, 78)],
            "campos": [("Período do afastamento:", f"{data_br(p.inicio)} a {data_br(p.fim)}"), ("Duração:", dias_texto(p.dias)),
                       ("Motivo:", motivo)],
            "local_data": f"{CIDADE}, {data_extenso(p.inicio)}."}


def gerar_pdf(nome: str, p: Periodo, motivo: str | None = None) -> bytes:
    motivo = motivo or secrets.choice(MOTIVOS)
    t = linhas_do_documento(nome, p, motivo)
    pg = _Pagina()
    pg.carimbos()
    y = 735
    pg.texto(60, y, EMISSOR, 16, negrito=True)
    pg.texto(60, y - 18, "Emissor fictício — documento gerado pelo SinergIA para testar o envio de atestados", 9, cor=(0.35, 0.35, 0.4))
    pg.retangulo(60, y - 30, 475, 1, (0.6, 0.6, 0.65))
    pg.texto(60, y - 75, "ATESTADO MÉDICO", 20, negrito=True)
    y -= 120
    for linha in t["corpo"]:
        pg.texto(60, y, linha, 12)
        y -= 18
    y -= 18
    for rotulo, valor in t["campos"]:
        pg.texto(60, y, rotulo, 12, negrito=True)
        pg.texto(225, y, valor, 12)
        y -= 20
    y -= 30
    pg.texto(60, y, t["local_data"], 12)
    y -= 70
    pg.retangulo(60, y + 14, 280, 0.8, (0.2, 0.2, 0.25))
    pg.texto(60, y, ASSINATURA, 10)
    return _documento([pg], titulo="Documento sem validade - para teste - atestado ficticio")


# ------------------------------------------------------------------ PDF mínimo (texto e retângulos)
VERMELHO = (0.75, 0.08, 0.12)


class _Pagina:
    LARGURA, ALTURA = 595, 842  # A4 em pontos

    def __init__(self):
        self.ops: list[bytes] = []

    def retangulo(self, x: float, y: float, w: float, h: float, cor: tuple) -> None:
        self.ops.append(f"q {cor[0]:.3f} {cor[1]:.3f} {cor[2]:.3f} rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f Q".encode())

    def texto(self, x: float, y: float, s: str, tamanho: float, *, negrito: bool = False, cor: tuple = (0, 0, 0),
              vertical: bool = False) -> None:
        matriz = f"0 1 -1 0 {x:.1f} {y:.1f}" if vertical else f"1 0 0 1 {x:.1f} {y:.1f}"
        self.ops.append(f"BT /{'F2' if negrito else 'F1'} {tamanho} Tf {cor[0]:.3f} {cor[1]:.3f} {cor[2]:.3f} rg {matriz} Tm ".encode()
                        + _literal(s) + b" Tj ET")

    def carimbos(self) -> None:
        """Faixas no topo e no rodapé e o carimbo na margem esquerda: fora da área dos campos."""
        for y in (796, 18):
            self.retangulo(0, y, self.LARGURA, 28, VERMELHO)
            self.texto(self.LARGURA / 2 - len(CARIMBO) * 3.9, y + 9, CARIMBO, 13, negrito=True, cor=(1, 1, 1))
        self.texto(34, 230, CARIMBO, 11, negrito=True, cor=VERMELHO, vertical=True)

    def conteudo(self) -> bytes:
        return b"\n".join(self.ops)


def _literal(s: str) -> bytes:
    b = s.encode("cp1252", errors="replace")
    return b"(" + b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def _documento(paginas: list[_Pagina], titulo: str) -> bytes:
    objetos: list[bytes] = []

    def novo(corpo: bytes) -> int:
        objetos.append(corpo)
        return len(objetos)

    catalogo = novo(b"")  # preenchido depois (precisa do número do /Pages)
    raiz_paginas = novo(b"")
    fonte = {n: novo(f"<< /Type /Font /Subtype /Type1 /BaseFont /{b} /Encoding /WinAnsiEncoding >>".encode())
             for n, b in (("F1", "Helvetica"), ("F2", "Helvetica-Bold"))}
    filhos = []
    for pg in paginas:
        c = pg.conteudo()
        cont = novo(b"<< /Length %d >>\nstream\n" % len(c) + c + b"\nendstream")
        filhos.append(novo((f"<< /Type /Page /Parent {raiz_paginas} 0 R /MediaBox [0 0 {pg.LARGURA} {pg.ALTURA}] "
                            f"/Resources << /Font << /F1 {fonte['F1']} 0 R /F2 {fonte['F2']} 0 R >> >> /Contents {cont} 0 R >>").encode()))
    objetos[catalogo - 1] = f"<< /Type /Catalog /Pages {raiz_paginas} 0 R >>".encode()
    objetos[raiz_paginas - 1] = f"<< /Type /Pages /Kids [{' '.join(f'{f} 0 R' for f in filhos)}] /Count {len(filhos)} >>".encode()
    info = novo(b"<< /Title " + _literal(titulo) + b" /Producer (SinergIA - ferramenta de teste) >>")
    saida = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    posicoes = []
    for i, corpo in enumerate(objetos, 1):
        posicoes.append(len(saida))
        saida += b"%d 0 obj\n" % i + corpo + b"\nendobj\n"
    xref = len(saida)
    saida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    saida += b"".join(b"%010d 00000 n \n" % p for p in posicoes)
    saida += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, catalogo, info, xref)
    return bytes(saida)
