"""Detectores de dados sensíveis em português, sobre o Microsoft Presidio.

Quem chama: app.py. Não usa rede nem banco e nunca registra o texto em log.
Os tipos brasileiros (CPF, RG, PIS, telefone, CID, endereço) são regras nossas; os nomes vêm do modelo spaCy pt.
"""

from __future__ import annotations

import re
from functools import lru_cache

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import SpacyRecognizer

IDIOMA = "pt"
MINIMO = 0.5
ROTULOS = {"CPF": "CPF", "RG": "RG", "PIS": "PIS", "TELEFONE": "telefone", "EMAIL": "e-mail", "ENDERECO": "endereço", "CID": "CID",
           "SAUDE": "dado de saúde", "PERSON": "nome"}
# Doenças e sintomas que denunciam o estado de saúde. Palavras do dia a dia do atestado (médico, consulta) ficam de fora.
SAUDE = ["depress[ãa]o", "deprimid[oa]", "ansiedade", "p[âa]nico", "burnout", "bipolar", "esquizofrenia", "c[âa]ncer", "tumor", "hiv", "aids",
         "diabetes", "diab[ée]tic[oa]", "hipertens[ãa]o", "covid(?:-?19)?", "dengue", "gripe", "pneumonia", "asma", "bronquite",
         "enxaqueca", "epilepsia", "h[ée]rnia(?: de disco)?", "tendinite", "bursite", "les[ãa]o", "fratur\\w+", "cirurgia", "infec[çc][ãa]o",
         "gr[áa]vida", "gravidez", "gesta[çc][ãa]o", "aborto", "alcoolismo", "hepatite", "tuberculose", "lombalgia", "conjuntivite", "diarreia",
         "gastrite", "rem[ée]dio controlado", "antidepressivo", "quimioterapia", "virose", "press[ãa]o (?:alta|subiu|baixa)", "crise (?:renal|nervosa|convulsiva|al[ée]rgica)",
         "pedras? n[oa]s? rins?", "pedra no rim", "quebrei (?:o|a) \\w+", "torci (?:o|a) \\w+", "internad[oa]", "psiquiatra", "convuls[ãa]o"]
# O modelo de nomes confunde estas palavras com pessoas quando vêm com maiúscula.
NAO_NOMES = {"atestado", "sinergia", "cid", "cpf", "rg", "rh", "epi", "dr", "dra", "doutor", "doutora", "bom dia", "boa tarde", "boa noite",
             "oi", "olá", "obrigado", "obrigada", "pronto", "preciso", "quero", "segue", "recebi", "estou", "tô", "meu", "minha", "sim", "não",
             "entendi", "confira", "envie", "clínica", "hospital", "crm", "cro", "metalúrgica horizonte"}


def cpf_valido(texto: str) -> bool:
    n = [int(c) for c in re.sub(r"\D", "", texto)]
    if len(n) != 11 or len(set(n)) == 1:
        return False
    for t in (9, 10):
        d = sum(n[i] * (t + 1 - i) for i in range(t)) * 10 % 11 % 10
        if d != n[t]:
            return False
    return True


def pis_valido(texto: str) -> bool:
    n = [int(c) for c in re.sub(r"\D", "", texto)]
    if len(n) != 11 or len(set(n)) == 1:
        return False
    d = 11 - sum(a * b for a, b in zip(n, [3, 2, 9, 8, 7, 6, 5, 4, 3, 2], strict=False)) % 11
    return n[10] == (0 if d >= 10 else d)


class _Validado(PatternRecognizer):
    """Só aceita o número se o dígito verificador conferir (ou se vier formatado, para não deixar passar um erro de digitação)."""

    conferir = staticmethod(cpf_valido)
    formatado = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")

    def validate_result(self, pattern_text: str):
        return True if self.conferir(pattern_text) else (None if self.formatado.fullmatch(pattern_text) else False)


class _Cpf(_Validado):
    pass


class _Pis(_Validado):
    conferir = staticmethod(pis_valido)
    formatado = re.compile(r"\d{3}\.\d{5}\.\d{2}-\d")


def _padrao(classe, tipo: str, padroes: list[tuple[str, float]], contexto: list[str] | None = None):
    return classe(supported_entity=tipo, supported_language=IDIOMA, context=contexto,
                  patterns=[Pattern(f"{tipo}{i}", p, s) for i, (p, s) in enumerate(padroes)])


@lru_cache(maxsize=1)
def motor() -> AnalyzerEngine:
    nlp = NlpEngineProvider(nlp_configuration={
        "nlp_engine_name": "spacy", "models": [{"lang_code": IDIOMA, "model_name": "pt_core_news_md"}],
        "ner_model_configuration": {"model_to_presidio_entity_mapping": {"PER": "PERSON"},
                                    "labels_to_ignore": ["LOC", "ORG", "MISC"], "default_score": 0.6}}).create_engine()
    reg = RecognizerRegistry(supported_languages=[IDIOMA])
    for r in (
        _padrao(_Cpf, "CPF", [(r"(?<!\d)\d{3}[.\s]?\d{3}[.\s]?\d{3}[-.\s]?\d{2}(?!\d)", 0.5)], ["cpf"]),
        _padrao(_Pis, "PIS", [(r"(?<!\d)\d{3}\.?\d{5}\.?\d{2}-?\d(?!\d)", 0.5)], ["pis", "nis", "pasep"]),
        _padrao(PatternRecognizer, "RG", [(r"(?i)\b(?:rg|identidade)\W{0,3}(?:n[ºo.]?\W{0,2}|é\s)?\d[\d.\s-]{5,11}[\dxX]\b", 0.9),
                                          (r"\b\d{1,2}\.\d{3}\.\d{3}-[\dxX]\b", 0.7)]),
        _padrao(PatternRecognizer, "TELEFONE", [(r"(?<!\d)(?:\+?55\s?)?(?:\(\d{2}\)|\d{2})\s?9?\s?\d{4}[-\s]?\d{4}(?![\d])", 0.6),
                                                (r"(?<!\d)9\d{4}-?\d{4}(?!\d)", 0.6)]),
        _padrao(PatternRecognizer, "EMAIL", [(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", 0.95)]),
        _padrao(PatternRecognizer, "ENDERECO", [(r"(?i)\b(?:rua|r\.|avenida|av\.?|travessa|alameda|rodovia|estrada)\s+(?:d[aeo]s?\s+)?[^\W\d_][\w .ºª'-]{2,60}?,?\s*(?:n[ºo.]*\s*)?\d{1,5}\b", 0.85),
                                                (r"(?<!\d)\d{5}-\d{3}(?!\d)", 0.7)]),
        _padrao(PatternRecognizer, "CID", [(r"(?i)\bcid(?:[- ]?1[01])?\b\W{0,3}(?:é\s|[:=]\s*)?[A-Z]\d{2}(?:\.?\d{1,2})?\b", 0.95),
                                           (r"\b[A-TV-Z]\d{2}\.\d\b", 0.75)]),
        _padrao(PatternRecognizer, "PERSON", [(r"\b(?:[Dd]ra?\.?|[Dd]outora?)\s+[A-ZÀ-Ú][^\W\d_]+(?:\s+(?:d[aeo]s?\s+)?[A-ZÀ-Ú][^\W\d_]+){0,3}", 0.7),
                                              (r"(?i)\b(?<=me chamo )[^\W\d_]{2,}(?:\s+(?:d[aeo]s?\s+)?[^\W\d_]{2,}){0,3}", 0.7),
                                              (r"(?i)(?<=meu nome é )[^\W\d_]{2,}(?:\s+(?:d[aeo]s?\s+)?[^\W\d_]{2,}){0,3}", 0.7)]),
        _padrao(PatternRecognizer, "SAUDE", [(r"(?i)\b(?:" + "|".join(SAUDE) + r")\b", 0.8)]),
        SpacyRecognizer(supported_language=IDIOMA, supported_entities=["PERSON"]),
    ):
        reg.add_recognizer(r)
    return AnalyzerEngine(nlp_engine=nlp, registry=reg, supported_languages=[IDIOMA])


def _nome_plausivel(texto: str, inicio: int, fim: int) -> bool:
    trecho = texto[inicio:fim]
    # Uma palavra só no começo da frase costuma ser verbo com maiúscula ("Moro na rua...").
    if " " not in trecho.strip() and re.search(r"(^|[.!?\n]\s*)$", texto[:inicio]):
        return False
    t = trecho.strip(" .,:;!?\n").lower()
    return len(t) > 2 and t not in NAO_NOMES and not any(c.isdigit() for c in t) and (trecho[:1].isupper() or trecho.lower().startswith(("dr", "doutor")) or texto[:inicio].lower().endswith(("me chamo ", "meu nome é ")))


def detectar(texto: str) -> list[dict]:
    """[{tipo, inicio, fim, confianca}] sem sobreposição. Na dúvida entre dois tipos, fica o mais confiável."""
    achados = [a for a in motor().analyze(text=texto, language=IDIOMA, score_threshold=MINIMO)
               if a.entity_type != "PERSON" or _nome_plausivel(texto, a.start, a.end)]
    escolhidos: list = []
    for a in sorted(achados, key=lambda a: (-a.score, -(a.end - a.start))):
        if all(a.end <= e.start or a.start >= e.end for e in escolhidos):
            escolhidos.append(a)
    return [{"tipo": "NOME" if a.entity_type == "PERSON" else a.entity_type, "inicio": a.start, "fim": a.end, "confianca": round(a.score, 2)}
            for a in sorted(escolhidos, key=lambda a: a.start)]


def mascarar(texto: str, achados: list[dict]) -> str:
    """Troca cada achado por [TIPO], sem volta (anonimizador do Presidio)."""
    from presidio_anonymizer import AnonymizerEngine
    from presidio_anonymizer.entities import OperatorConfig, RecognizerResult

    return AnonymizerEngine().anonymize(
        text=texto, analyzer_results=[RecognizerResult(a["tipo"], a["inicio"], a["fim"], a["confianca"]) for a in achados],
        operators={t: OperatorConfig("replace", {"new_value": f"[{t}]"}) for t in {a["tipo"] for a in achados}}).text
