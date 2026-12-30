"""Same trades, same purged yearly walk-forward: model type x input set. Only trades closed before 2024-09-18.
Exploratory (written after the OOS was seen); it is not used to pick or tune anything. AUC is pooled per fold, weighted by n."""
import warnings
import numpy as np, pandas as pd, lightgbm as lgb
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score
from ml_common import load
from smc_ml_eval import DA
warnings.filterwarnings("ignore")
CUT, DAY = pd.Timestamp("2024-09-18"), pd.Timedelta(days=1)
IN = {"8 (Overlay)": ["ADX", "RSI", "ATRx1000", "EMADiff", "SMCBias", "SMCZone", "SMCBuyQ", "SMCSellQ"],
      "24 (Meta)": DA, "Score only": ["Score"]}
MODELS = {"LR": lambda s: LogisticRegression(C=0.05, max_iter=1000),
          "LightGBM": lambda s: lgb.LGBMClassifier(n_estimators=250, learning_rate=0.03, num_leaves=8, min_child_samples=150,
              subsample=0.8, subsample_freq=1, colsample_bytree=0.7, reg_lambda=10.0, random_state=s, verbose=-1, n_jobs=4),
          "NN 16-8": lambda s: MLPClassifier((16, 8), early_stopping=True, random_state=s, max_iter=300)}
m5 = pd.concat([load("p4dev_smc"), load("p4val_smc")])
m15 = pd.concat([load("m15dev"), load("m15val")])
D = {"M5": (m5, ["2020", "2021", "2022", "2023", "2024"]),
     "M15 as shipped": (m15, ["2022-07", "2023", "2024"]),
     "M15 real bars only (>=2021-07)": (m15[m15.Time >= "2021-07-01"], ["2022-07", "2023", "2024"])}
for name, (d, starts) in D.items():
    d = d[d.ExitTime < CUT].sort_values("Time").reset_index(drop=True)
    edges = [pd.Timestamp(s) for s in starts] + [CUT]
    print(f"\n{name}: n={len(d)}")
    for iname, cols in IN.items():
        for mname, mk in MODELS.items():
            seeds = range(5) if mname == "NN 16-8" else [7]
            res = []
            for s in seeds:
                a = []
                for t0, t1 in zip(edges, edges[1:]):
                    tr, te = d[d.ExitTime < t0 - DAY], d[(d.Time >= t0) & (d.Time < t1)]
                    p = make_pipeline(StandardScaler(), mk(s)).fit(tr[cols], tr.Win).predict_proba(te[cols])[:, 1]
                    a.append((roc_auc_score(te.Win, p), len(te)))
                res.append(np.average([x for x, _ in a], weights=[n for _, n in a]))
            print(f"  {iname:12s} {mname:9s} AUC {np.mean(res):.3f}")
