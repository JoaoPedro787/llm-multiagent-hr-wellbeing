"""Gera os artefatos auxiliares a partir do modelo JA TREINADO (sem retreinar nada).

- valores_medios.json : média de cada uma das 39 entradas nas 247 pessoas de treino
                        (mesma divisão do notebook: 80/20 estratificada, semente 42),
                        na codificação do dataset.
- metadados.json      : arquitetura, ordem de importância (permutação, notebook), métricas
                        do notebook e medição dos modos simplificado/detalhado no conjunto de teste.
Uso: python ferramentas/gerar_artefatos.py caminho/occupational_stress.csv
"""
import hashlib, json, sys
from pathlib import Path
import numpy as np, pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.metrics import (accuracy_score, balanced_accuracy_score, f1_score, recall_score, roc_auc_score)

RAIZ = Path(__file__).resolve().parents[1]
MOD = RAIZ / "app" / "modelo"
prep = json.loads((MOD / "preprocessamento.json").read_text(encoding="utf-8"))
P = np.load(MOD / "mlp_pesos.npz")
W1, b1, W2, b2 = (P[k].astype(np.float64) for k in ("W1", "b1", "W2", "b2"))
F = prep["features"]; mn = np.array(prep["minimo"]); mx = np.array(prep["maximo"])

def rede(M):
    Z = np.clip((M - mn) / (mx - mn), 0, 1)
    h = np.maximum(0, Z @ W1.T + b1)
    return 1 / (1 + np.exp(-(h @ W2.T + b2).ravel()))

df = pd.read_csv(sys.argv[1])
os_cols = [f"OS{i}" for i in range(1, 42)]
s = df[os_cols].sum(axis=1)
y = ((s - s.min()) / (s.max() - s.min()) >= 0.5).astype(int).values
X = df[F]
Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)
medias = Xtr.mean()

OBRIG = ["JS23", "JS32", "JS24", "JS35", "JS30", "JS31", "JS33", "JS36"]
FIXAS = ["Sperm quality", "JP4", "JP5", "JP6", "Household income", "Educational level"]

def met(p):
    pr = (p >= 0.5).astype(int)
    return {"acuracia": round(accuracy_score(yte, pr), 3),
            "acuracia_balanceada": round(balanced_accuracy_score(yte, pr), 3),
            "f1_macro": round(f1_score(yte, pr, average="macro"), 3),
            "recall_estresse": round(recall_score(yte, pr, pos_label=0), 3),
            "recall_sem_estresse": round(recall_score(yte, pr, pos_label=1), 3),
            "roc_auc": round(roc_auc_score(yte, p), 3)}

def com_medias(manter):
    M = Xte.copy().astype(float)
    for f in F:
        if f not in manter:
            M[f] = medias[f]
    return M.values

completo = met(rede(Xte.values.astype(float)))
simpl = met(rede(com_medias(OBRIG)))
detal = met(rede(com_medias([f for f in F if f not in FIXAS])))

# ordem de importância (permutação no teste, 30 repetições, semente 42) — reproduz o notebook
rng = np.random.default_rng(42); Zt = Xte.values.astype(float); base = roc_auc_score(yte, rede(Zt)); imp = {}
for j, f in enumerate(F):
    q = []
    for _ in range(30):
        Z = Zt.copy(); Z[:, j] = rng.permutation(Z[:, j]); q.append(base - roc_auc_score(yte, rede(Z)))
    imp[f] = float(np.mean(q))
ordem = sorted(F, key=lambda f: -imp[f])

(MOD / "valores_medios.json").write_text(json.dumps(
    {"descricao": "Média de cada entrada nas 247 pessoas de treino (divisão 80/20 estratificada, semente 42), "
                  "na codificação do dataset (itens (-) já invertidos).",
     "medias": {f: round(float(medias[f]), 4) for f in F}}, ensure_ascii=False, indent=2), encoding="utf-8")

meta = {
    "nome": "SinergIA - Testes de Estresse",
    "versao_modelo": "mlp-39-8-1-v1",
    "hash_pesos_sha256": hashlib.sha256((MOD / "mlp_pesos.npz").read_bytes()).hexdigest(),
    "arquitetura": {"entradas": 39, "oculta": 8, "ativacao_oculta": "ReLU", "saida": 1, "ativacao_saida": "sigmoid",
                    "parametros": int(W1.size + b1.size + W2.size + b2.size),
                    "regularizacao": "L2 = 0,03 nos pesos; dropout 0,3 no treino",
                    "otimizador": "Adam (lr = 0,01), lote completo, 600 épocas",
                    "perda": "Binary Cross-Entropy com peso de classe"},
    "rotulo": "Soma de OS1–OS41 normalizada (Min-Max); < 0,5 = Estresse, ≥ 0,5 = Sem estresse",
    "dados": {"pessoas": 309, "estresse": 105, "sem_estresse": 204, "treino": 247, "teste": 62},
    "importancia_permutacao": {f: round(imp[f], 4) for f in ordem},
    "ordem_importancia": ordem,
    "obrigatorias": OBRIG,
    "fixas_sensiveis": FIXAS,
    "complementares": [f for f in ordem if f not in OBRIG and f not in FIXAS],
    "metricas_notebook": {
        "validacao_cruzada_10x3": {"acuracia": [0.787, 0.071], "acuracia_balanceada": [0.794, 0.072],
                                   "f1_macro": [0.774, 0.072], "recall_estresse": [0.816, 0.121],
                                   "recall_sem_estresse": [0.773, 0.094], "roc_auc": [0.862, 0.075]},
        "teste_62_pessoas": completo,
        "comparacao_cnn_5_sementes": {"mlp_acuracia_balanceada": [0.788, 0.030], "cnn_acuracia_balanceada": [0.682, 0.044],
                                      "mlp_roc_auc": [0.86, 0.039], "cnn_roc_auc": [0.79, 0.063]}},
    "metricas_modos_teste": {"completo_39_respostas": completo, "detalhado_33_respostas": detal,
                             "simplificado_8_respostas": simpl},
}
(MOD / "metadados.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(meta["metricas_modos_teste"], indent=1)); print("complementares:", meta["complementares"])
