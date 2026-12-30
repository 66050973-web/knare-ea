"""Audit the ONNX files used/shipped with the EA.
 1) KNARES_Model.onnx: is it just the random PyTorch initialisation from scripts/generate_onnx.py?
 2) KNARES_Meta.onnx: does it equal scikit-learn? (row-by-row parity, float32 like the EA)
Only trades closed before 2024-09-18 are used for the AUC.
Usage: python check_onnx_models.py [path/to/KNARES_Model.onnx]"""
import json, os, sys
import numpy as np, onnx, onnxruntime as ort
from onnx import numpy_helper as nh
from scipy.stats import kstest
from sklearn.metrics import roc_auc_score
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from smc_ml_eval import pre_data, DA, make, TS, DAY

d = pre_data()
if len(sys.argv) > 1:
    path = sys.argv[1]; m = onnx.load(path); W = {i.name: nh.to_array(i) for i in m.graph.initializer}
    allu = []
    for layer, fan_in in (("fc.0", 8), ("fc.2", 16), ("fc.4", 8)):
        for part in ("weight", "bias"):
            a = W[f"{layer}.{part}"].ravel(); lim = 1 / np.sqrt(fan_in); allu.append(a / lim)
            print(f"{layer}.{part:6s} n={a.size:3d} max|w|={np.abs(a).max():.4f}  init limit 1/sqrt({fan_in})={lim:.4f}  inside={np.abs(a).max() <= lim}")
    u = np.concatenate(allu); k = kstest(u, "uniform", args=(-1, 2))
    print(f"all {u.size} params / limit: max={np.abs(u).max():.4f}, KS vs Uniform(-1,1) p={k.pvalue:.3f}")
    s = ort.InferenceSession(path)
    for tf, g in d.groupby("TFsrc"):
        # the 8 inputs in EnsembleScorer.mqh; ATR% = ATR/ask*1000, EMA diff in price units
        X = np.c_[g.ADX, g.RSI, g.ATRx1000, g.EMADiff, g.SMCBias, g.SMCZone, g.SMCBuyQ, g.SMCSellQ].astype(np.float32)
        p = s.run(None, {"input": X})[0].ravel()
        print(f"{tf}: n={len(g)} output min/median/max={p.min():.3f}/{np.median(p):.3f}/{p.max():.3f}  share >= AIConfidenceThreshold 0.50: {(p >= .5).mean():.1%}  >= MinEntryConfidence 0.75: {(p >= .75).mean():.1%}  AUC={roc_auc_score(g.Win, p):.3f}")

tr = d[(d.TFsrc == "M5") & (d.ExitTime < TS("2024-09-18"))]
sk = make("LR_C0.05").fit(tr[DA], tr.Win); s = ort.InferenceSession(os.path.join(HERE, "..", "ea_side", "KNARES_Meta.onnx"))
X = d[DA].values.astype(np.float32); p = np.array([s.run(None, {"input": x[None]})[0].item() for x in X]); q = sk.predict_proba(d[DA])[:, 1]
js = json.load(open(os.path.join(HERE, "..", "ml_data", "KNARES_Meta_v2.json"))); r = 1 / (1 + np.exp(-(d[DA].values @ np.array(js["w"]) + js["b"])))
print(f"KNARES_Meta.onnx vs scikit-learn on {len(d)} trades: max|diff|={np.abs(p - q).max():.2e}; vs json weights {np.abs(p - r).max():.2e}; gate(0.45) disagreements={((p >= .45) != (q >= .45)).sum()}")
print("Meta P(win) on training trades by timeframe (feature-only):", {t: (round(float(p[i].mean()), 4), round(float(p[i].std()), 4)) for t, i in ((t, (d.TFsrc == t).values) for t in ("M15", "M5"))})
assert np.abs(p - q).max() < 1e-5
