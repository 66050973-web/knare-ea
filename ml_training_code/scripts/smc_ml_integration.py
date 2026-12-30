"""Implements docs/SMC_ML_INTEGRATION_TH.md: ML trained on signals BEFORE the SMC filter. Pre-2024-09-18 only, never reads OOS.
Simulation on recorded trades, NOT an MT5 backtest."""
import json, os, warnings
import numpy as np, pandas as pd
from sklearn.metrics import roc_auc_score
from ml_common import load
from smc_ml_eval import make, FEATS, CUT, DAY, OUTD
warnings.filterwarnings("ignore")
d = load("train"); d = d[d.ExitTime < CUT].reset_index(drop=True)
buy = d.Dir > 0
d["SMC_ok"] = np.where(buy, d.SMCBias != -1, (d.SMCBias == -1) & (d.SMCZone != 1))
d["Aligned"] = (d.SMCBias_d > 0) * 1; d["Conflict"] = (d.SMCBias_d < 0) * 1
d["GoodZone"] = np.where(buy, d.SMCZone == 1, d.SMCZone == 3) * 1; d["BadZone"] = np.where(buy, d.SMCZone == 3, d.SMCZone == 1) * 1
d["SMCQ_diff"] = d.SMCQ_d - d.SMCQ_opp
d["SMC_ok_i"] = d.SMC_ok.astype(int); d["Aligned_x_Good"] = d.Aligned * d.GoodZone; d["Aligned_x_Bad"] = d.Aligned * d.BadZone
noS = FEATS["noSMC_noScore"]
F = {"C": noS, "D": FEATS["full"] + ["Aligned", "Conflict", "GoodZone", "BadZone", "SMCQ_diff", "SMC_ok_i", "Aligned_x_Good", "Aligned_x_Bad"]}
edges = [pd.Timestamp(f"{y}-01-01") for y in range(2020, 2025)] + [CUT]
out = {}
for m in ("LR_C0.05", "LGBM_250x8"):
    parts = []; auc = {"C": [], "D": []}
    for t0, t1 in zip(edges, edges[1:]):
        tr, te = d[d.ExitTime < t0 - DAY], d[(d.Time >= t0) & (d.Time < t1)].copy()
        # thresholds need out-of-sample-like scores: last 25% of the training rows are scored by a model fitted on the first 75%
        k = int(len(tr) * .75); a, b = tr.iloc[:k], tr.iloc[k:]
        a = a[a.ExitTime < b.Time.iloc[0] - DAY]
        for arm, f in F.items():
            pb = make(m).fit(a[f], a.Win).predict_proba(b[f])[:, 1]
            p = make(m).fit(tr[f], tr.Win).predict_proba(te[f])[:, 1]
            auc[arm].append(roc_auc_score(te.Win, p))
            te[arm] = p >= np.quantile(pb, 1 - b.SMC_ok.mean())
            if arm == "D": te["E"] = te.SMC_ok & (p >= np.quantile(pb[b.SMC_ok.values.astype(bool)], .5))
        te["A"] = True; te["B"] = te.SMC_ok.astype(bool); parts.append(te)
    x = pd.concat(parts); wk = x.Time.dt.to_period("W").astype(str).factorize()[0]; n = wk.max() + 1
    arms = list("ABCDE"); W = x[arms].values.astype(float); R = x.R.values
    num = np.stack([np.bincount(wk, W[:, i] * R, n) for i in range(5)]); den = np.stack([np.bincount(wk, W[:, i], n) for i in range(5)])
    rng = np.random.default_rng(11); c = rng.multinomial(n, np.ones(n) / n, 10000).astype(float)
    B = (c @ num.T) / (c @ den.T); ci = lambda v: [round(float(q), 4) for q in np.quantile(v, [.025, .975])]
    print(f"\n{m}  AUC C {np.mean(auc['C']):.3f}  D {np.mean(auc['D']):.3f}"); res = {}
    for i, s in enumerate(arms):
        t = x[x[s]]; pr = t.Pnl
        res[s] = dict(n=len(t), buy=round(float((t.Dir > 0).mean()), 2), win=round(float(t.Win.mean()), 3), meanR=round(float(t.R.mean()), 4), ci=ci(B[:, i]),
                      PF=round(float(pr[pr > 0].sum() / -pr[pr < 0].sum()), 3), net=round(float(pr.sum())), byyear=t.groupby(t.Time.dt.year).R.mean().round(3).tolist())
        print(s, res[s])
    for u, v in ("BA", "CA", "DA", "DB", "DC", "EB", "ED"):
        i, j = arms.index(u), arms.index(v)
        yr = (x[x[u]].groupby(x.Time.dt.year).R.mean() - x[x[v]].groupby(x.Time.dt.year).R.mean()).round(3).tolist()
        res[u + "-" + v] = dict(d=round(res[u]["meanR"] - res[v]["meanR"], 4), ci=ci(B[:, i] - B[:, j]), byyear=yr); print(u, "-", v, res[u + "-" + v])
    out[m] = res
json.dump(out, open(os.path.join(OUTD, "integration_walkforward.json"), "w"), indent=1)
