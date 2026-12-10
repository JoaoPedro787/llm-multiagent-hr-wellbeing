"""Inferência da MLP 39 -> 8 (ReLU) -> 1 (sigmoid) somente com numpy.

Os pesos e a normalização vêm do notebook MLP_Estresse_Ocupacional.ipynb e NÃO são alterados aqui.
"""
import json
from pathlib import Path

import numpy as np

PASTA_MODELO = Path(__file__).resolve().parent / "modelo"

with open(PASTA_MODELO / "preprocessamento.json", encoding="utf-8") as _f:
    PREP = json.load(_f)

_P = np.load(PASTA_MODELO / "mlp_pesos.npz")
_N = len([k for k in _P.files if k.startswith("W")])
CAMADAS = [(_P[f"W{k}"].astype(np.float64), _P[f"b{k}"].astype(np.float64)) for k in range(1, _N + 1)]

FEATURES = PREP["features"]                     # ordem original das 39 entradas
_MIN = np.array(PREP["minimo"], dtype=np.float64)
_MAX = np.array(PREP["maximo"], dtype=np.float64)
LIMIAR = float(PREP["limiar"])

assert len(FEATURES) == 39 and CAMADAS[0][0].shape == (8, 39), "Artefatos do modelo inconsistentes"


def normalizar(vetor_codificado):
    """Min-Max aprendido no treino, cortado em [0, 1]. Recebe valores na codificação do dataset."""
    x = np.asarray(vetor_codificado, dtype=np.float64)
    return np.clip((x - _MIN) / np.where(_MAX > _MIN, _MAX - _MIN, 1.0), 0.0, 1.0)


def rede(x_normalizado):
    """Devolve P(sem estresse) para um vetor (39,) já normalizado."""
    h = np.asarray(x_normalizado, dtype=np.float64)
    for W, b in CAMADAS[:-1]:
        h = np.maximum(0.0, W @ h + b)
    W, b = CAMADAS[-1]
    z = float((W @ h + b)[0])
    return float(1.0 / (1.0 + np.exp(-z)))
