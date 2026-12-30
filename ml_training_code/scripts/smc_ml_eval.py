"""SMC + ML evaluation, implements docs/ML_EVAL_PLAN_TH.md.

  python smc_ml_eval.py select   # purged walk-forward on trades closed before 2024-09-18 -> frozen_config.json
  python smc_ml_eval.py oos      # ONE run on the OOS with the committed config -> oos_results.json (refuses to run twice)

This is a re-weighting of trades already recorded in CSV, NOT an MT5 backtest.
"""
import hashlib, json, os, subprocess, sys, warnings
import numpy as np, pandas as pd
import lightgbm as lgb
import onnxruntime as ort
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ml_common import load, RAW, DIRADJ
warnings.filterwarnings("ignore")

OUTD = os.path.join(HERE, "..", "ml_data", "eval")
CFG, RES = os.path.join(OUTD, "frozen_config.json"), os.path.join(OUTD, "oos_results.json")
EMBEDDED = os.path.join(HERE, "..", "ea_side", "KNARES_Meta.onnx")
CUT = pd.Timestamp("2024-09-18")
DAY = pd.Timedelta(days=1)
DA = [c for c in RAW if c not in ("EMADiffATR", "ZScore", "HTFTrend", "SMCBias", "RSI", "BBPos", "DonchianPos")] + DIRADJ + ["Dir", "IsTrend"]
SMC = ["SMCZone", "SMCBuyQ", "SMCSellQ", "SMCBias_d", "SMCQ_d", "SMCQ_opp"]
FEATS = {"full": DA, "noSMC": [c for c in DA if c not in SMC],
         "noSMC_noScore": [c for c in DA if c not in SMC + ["Score", "Confidence"]]}
TS = pd.Timestamp
FOLDS = {"U1": [TS("2022-01-01"), TS("2022-07-01"), TS("2023-01-01"), TS("2023-07-01"), TS("2024-01-01"), CUT],
         "U2": [TS(f"{y}-01-01") for y in range(2020, 2025)] + [CUT]}
SOURCES = {"U1": ["M15", "M5", "M5+M15"], "U2": ["M5"]}
TARGET = {"U1": "M15", "U2": "M5"}
LRS = {f"LR_C{c}": c for c in (0.005, 0.05, 0.5)}
GBS = {"LGBM_250x8": (250, 8), "LGBM_100x4": (100, 4)}
SIZINGS = [(0.25, 0.5), (0.5, 0.5), (0.5, 0.75)]
NB = 10_000


def make(name):
    if name in LRS:
        return make_pipeline(StandardScaler(), LogisticRegression(C=LRS[name], max_iter=1000))
    n, leaves = GBS[name]
    return lgb.LGBMClassifier(n_estimators=n, learning_rate=0.03, num_leaves=leaves, min_child_samples=150, subsample=0.8,
                              subsample_freq=1, colsample_bytree=0.7, reg_lambda=10.0, random_state=7, verbose=-1, n_jobs=4)


def pre_data():
    m15 = pd.concat([load("m15dev"), load("m15val")]); m5 = pd.concat([load("p4dev_smc"), load("p4val_smc")])
    m15["TFsrc"], m5["TFsrc"] = "M15", "M5"
    d = pd.concat([m15, m5]).sort_values("Time", kind="stable").reset_index(drop=True)
    return d[d.ExitTime < CUT].reset_index(drop=True)


def train_rows(pre, source, t0):
    return pre[pre.TFsrc.isin(source.split("+")) & (pre.ExitTime < t0 - DAY)]


def fit_predict(pre, t0, te, u, model, source, feats="full"):
    """P(win) on te, standardised with the mean/sd of P(win) on the target-timeframe training rows."""
    tr, c = train_rows(pre, source, t0), FEATS[feats]
    m = make(model).fit(tr[c], tr.Win)
    ref = m.predict_proba(train_rows(pre, TARGET[u], t0)[c])[:, 1]
    return m.predict_proba(te[c])[:, 1], ref


def size(p, ref, k, d):
    return np.clip(1 + k * (p - ref.mean()) / ref.std(), 1 - d, 1 + d)


# ---------- metrics ----------
def stats(w, d):
    """Metrics at equal mean exposure (mean weight 1 over ALL listed trades, 1 = 0.01 lot)."""
    w = np.asarray(w, float); raw = w.mean(); w = w / raw
    pnl = w * d.Pnl.values
    eq = np.r_[0, np.cumsum(pnl[np.argsort(d.ExitTime.values, kind="stable")])]
    loss = -pnl[pnl < 0].sum()
    risk = (d.Entry - d.SL).abs().values
    return dict(n_trades=int((w > 0).sum()), net_usd=float(pnl.sum()), PF=float(pnl[pnl > 0].sum() / loss),
                meanR=float((w * d.R).sum() / w.sum()), maxDD_usd=float((np.maximum.accumulate(eq) - eq).max()),
                raw_mean_weight=float(raw), rel_risk_exposure=float((w * risk).sum() / risk.sum()))


def week_blocks(d):
    return d.Time.dt.to_period("W").astype(str).factorize()[0]


def boot_counts(d, seed=11):
    """Bootstrap multiplicity of every trade when calendar weeks are resampled with replacement (NB x n)."""
    b = week_blocks(d); nb = b.max() + 1; rng = np.random.default_rng(seed)
    c = np.stack([np.bincount(rng.integers(0, nb, nb), minlength=nb) for _ in range(NB)]).astype(np.float32)
    return c, b


def boot(w, d, cb):
    """Bootstrap draws of net, PF, meanR; exposure re-normalised to mean 1 in every resample."""
    c, b = cb; nb = c.shape[1]
    agg = lambda x: c @ np.bincount(b, weights=x, minlength=nb)
    w = np.asarray(w, float); pnl, R = d.Pnl.values, d.R.values
    sw, sn = agg(w), agg(np.ones(len(d)))
    pos, neg = agg(w * np.maximum(pnl, 0)), agg(w * np.maximum(-pnl, 0))
    f = sn / sw
    return dict(net_usd=(pos - neg) * f, PF=pos / neg, meanR=agg(w * R) / sw)


def ci(x):
    return [float(v) for v in np.percentile(x, [2.5, 97.5])]


def compare(arms, d, seed=11):
    cb = boot_counts(d, seed); B = {k: boot(w, d, cb) for k, w in arms.items()}
    S = {k: stats(w, d) for k, w in arms.items()}
    for k in arms:
        S[k]["CI95"] = {m: ci(B[k][m]) for m in B[k]}

    def diff(a, b):
        return {m: dict(delta=S[a][m] - S[b][m], CI95=ci(B[a][m] - B[b][m])) for m in ("net_usd", "PF", "meanR")}
    pairs = [("B_gate", "A_smc"), ("C_size", "A_smc"), ("C_size", "B_gate"), ("C_size", "D_noSMC"), ("C_size", "D2_noSMC_noScore"),
             ("D_noSMC", "A_smc"), ("F_ensemble", "A_smc"), ("F_ensemble", "C_size")]
    return dict(arms=S, diffs={f"{a} - {b}": diff(a, b) for a, b in pairs}, random=randomise(arms, d))


def randomise(arms, d, seed=23):
    rng = np.random.default_rng(seed); out = {}
    R, pnl = d.R.values, d.Pnl.values
    for name in ("C_size", "B_gate", "D_noSMC", "F_ensemble"):
        w = np.asarray(arms[name], float); w = w / w.mean()
        P = np.stack([rng.permutation(w) for _ in range(NB)])
        r, net = P @ R / len(R), P @ pnl
        pos, neg = P @ np.maximum(pnl, 0), P @ np.maximum(-pnl, 0)
        obs_r, obs_n = float(w @ R / len(R)), float(w @ pnl)
        out[name] = dict(random_meanR=float(r.mean()), random_meanR_95=ci(r), random_net=float(net.mean()), random_net_95=ci(net),
                         random_PF=float((pos / neg).mean()), p_meanR=float((1 + (r >= obs_r).sum()) / (NB + 1)),
                         p_net=float((1 + (net >= obs_n).sum()) / (NB + 1)))
        dd = []
        order = np.argsort(d.ExitTime.values, kind="stable")
        for row in P[:2000]:
            e = np.r_[0, np.cumsum((row * pnl)[order])]; dd.append((np.maximum.accumulate(e) - e).max())
        out[name].update(random_maxDD=float(np.mean(dd)), random_maxDD_95=ci(dd))
    return out


def discrete(w, d):
    """What the broker would actually execute: lot step 0.01, minimum 0.01, nearest rounding."""
    rows = []
    for base in (0.01, 0.02, 0.04, 0.10):
        lots = np.maximum(0.01, np.floor(base * np.asarray(w) / 0.01 + 0.5) * 0.01)
        s = stats(lots, d)
        rows.append(dict(base_lot=base, mean_lot=float(lots.mean()), distinct_lots=sorted({round(float(x), 2) for x in lots}),
                         net_usd_actual=float((lots / 0.01 * d.Pnl).sum()), net_per_001=s["net_usd"], PF=s["PF"], meanR=s["meanR"]))
    return rows


# ---------- phase 1 ----------
def fold_auc(oof, col):
    g = [(len(x), roc_auc_score(x.Win, x[col])) for _, x in oof.groupby("fold")]
    return [round(a, 4) for _, a in g], float(np.average([a for _, a in g], weights=[n for n, _ in g]))


def auc_diff_se(oof, a, b, n=1000):
    rng = np.random.default_rng(5); blk = week_blocks(oof); groups = [np.where(blk == i)[0] for i in range(blk.max() + 1)]; out = []
    for _ in range(n):
        s = oof.iloc[np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])]
        out.append(fold_auc(s, a)[1] - fold_auc(s, b)[1])
    return float(np.std(out))


def walkforward(pre, u, spec_cols):
    """spec_cols: name -> (model, source, feats). Returns OOF frame with p_ and ref-stat columns."""
    parts, t = [], FOLDS[u]
    for i in range(len(t) - 1):
        te = pre[(pre.TFsrc == TARGET[u]) & (pre.Time >= t[i]) & (pre.Time < t[i + 1])].copy(); te["fold"] = i
        for name, (m, s, f) in spec_cols.items():
            p, ref = fit_predict(pre, t[i], te, u, m, s, f)
            te[name], te[name + "|mu"], te[name + "|sd"] = p, ref.mean(), ref.std()
        parts.append(te)
    return pd.concat(parts).reset_index(drop=True)


def z_size(d, name, k, c):
    return np.clip(1 + k * (d[name] - d[name + "|mu"]) / d[name + "|sd"], 1 - c, 1 + c).values


def add_ens(oof, name, a, b):
    """mean P(win); reference mean/sd: mean of the two (sd of a mean of two highly correlated scores)."""
    oof[name] = (oof[a] + oof[b]) / 2
    oof[name + "|mu"] = (oof[a + "|mu"] + oof[b + "|mu"]) / 2; oof[name + "|sd"] = (oof[a + "|sd"] + oof[b + "|sd"]) / 2


def select():
    pre = pre_data(); print("pre-OOS rows", pre.TFsrc.value_counts().to_dict(), "last exit", pre.ExitTime.max())
    cfg, report = {}, {}
    for u in ("U1", "U2"):
        specs = {f"{m}@{s}": (m, s, "full") for s in SOURCES[u] for m in list(LRS) + list(GBS)}
        oof = walkforward(pre, u, specs)
        auc = {n: fold_auc(oof, n) for n in specs}
        best_lr = max((n for n in specs if n.startswith("LR")), key=lambda n: auc[n][1])
        best_gb = max((n for n in specs if n.startswith("LGBM")), key=lambda n: auc[n][1])
        add_ens(oof, "ENS", best_lr, best_gb); auc["ENS"] = fold_auc(oof, "ENS")
        chosen, why = best_lr, []
        for alt in (best_gb, "ENS"):
            dl, se = auc[alt][1] - auc[best_lr][1], auc_diff_se(oof, alt, best_lr)
            why.append(f"{alt} - {best_lr}: dAUC={dl:+.4f}, SE={se:.4f}")
            if dl > se and auc[alt][1] > auc[chosen][1]: chosen = alt
        single = best_gb if chosen == best_gb else best_lr
        base = float(oof.R.mean()); siz = {}
        for k, c in SIZINGS:
            w = z_size(oof, single, k, c); siz[f"{k}/{c}"] = float((w * oof.R).sum() / w.sum() - base)
        b = max(siz, key=siz.get); wf_pass = siz[b] > 0
        k, c = (float(x) for x in b.split("/")) if wf_pass else (0.25, 0.5)
        m, s, _ = specs[single]
        extra = walkforward(pre, u, {"gate": ("LR_C0.05", "M5", "full"), "D": (m, s, "noSMC"), "D2": (m, s, "noSMC_noScore")})
        arms = {"A_smc": np.ones(len(oof)), "B_gate": (extra.gate >= 0.45).astype(float).values, "C_size": z_size(oof, single, k, c),
                "D_noSMC": z_size(extra, "D", k, c), "D2_noSMC_noScore": z_size(extra, "D2", k, c), "F_ensemble": z_size(oof, "ENS", k, c)}
        report[u] = dict(auc={n: dict(folds=a[0], mean=round(a[1], 4)) for n, a in auc.items()},
                         auc_ablation={n: fold_auc(extra, n)[1] for n in ("gate", "D", "D2")},
                         selection=why, chosen=chosen, sizing_dMeanR=siz, walkforward=compare(arms, oof), discrete=discrete(arms["C_size"], oof))
        cfg[u] = dict(single=dict(model=m, source=s), selected_by_rule=chosen, ens=[best_lr, best_gb], k=k, d=c, gate_threshold=0.45, walkforward_positive=bool(wf_pass))
        show(u + " walk-forward", report[u]["walkforward"]); print("\n".join(why)); print("chosen", cfg[u]); print("sizing", siz)
        print(pd.DataFrame({n: v["folds"] + [v["mean"]] for n, v in report[u]["auc"].items()}).T.to_string())
        print("AUC gate/D/D2", report[u]["auc_ablation"])
    os.makedirs(OUTD, exist_ok=True)
    json.dump(cfg, open(CFG, "w"), indent=1); json.dump(report, open(os.path.join(OUTD, "walkforward_results.json"), "w"), indent=1)


# ---------- phase 2 ----------
def oos():
    if os.path.exists(RES): sys.exit("oos_results.json already exists: the plan allows ONE OOS run.")
    if subprocess.run(["git", "status", "--porcelain", "--", CFG, os.path.abspath(__file__)], capture_output=True, text=True, cwd=HERE).stdout.strip():
        sys.exit("commit frozen_config.json and this script first.")
    cfg = json.load(open(CFG)); pre = pre_data(); out = dict(note="OOS was already viewed in earlier work; simulation from CSV, not an MT5 backtest",
                                                            config_sha256=hashlib.sha256(open(CFG, "rb").read()).hexdigest())
    sess = ort.InferenceSession(EMBEDDED)
    for u, tag in (("U1", "m15oos"), ("U2", "final_oos")):
        te, c = load(tag), cfg[u]; te = te[te.Time >= CUT].reset_index(drop=True); t0 = CUT  # train rows: ExitTime < CUT - 1 day

        def arm(model, source, f="full"):
            p, ref = fit_predict(pre, t0, te, u, model, source, f); return p, ref
        m, s = c["single"]["model"], c["single"]["source"]
        pc, rc = arm(m, s); pd_, rd = arm(m, s, "noSMC"); p2, r2 = arm(m, s, "noSMC_noScore")
        (pl, rl), (pg, rg) = (arm(*n.split("@")) for n in c["ens"])
        pe = (pl + pg) / 2; ze = (pe - (rl.mean() + rg.mean()) / 2) / ((rl.std() + rg.std()) / 2)
        X = te[DA].values.astype(np.float32)
        pb = np.concatenate([sess.run(None, {"input": x[None]})[0] for x in X]).ravel()
        k, d = c["k"], c["d"]
        arms = {"A_smc": np.ones(len(te)), "B_gate": (pb >= 0.45).astype(float), "C_size": size(pc, rc, k, d), "D_noSMC": size(pd_, rd, k, d),
                "D2_noSMC_noScore": size(p2, r2, k, d), "F_ensemble": np.clip(1 + k * ze, 1 - d, 1 + d)}
        r = compare(arms, te)
        r["auc"] = {n: float(roc_auc_score(te.Win, p)) for n, p in dict(gate_embedded=pb, C=pc, D=pd_, D2=p2, LR=pl, LGBM=pg, ensemble=pe).items()}
        r["discrete"] = discrete(arms["C_size"], te); r["span"] = [str(te.Time.min()), str(te.ExitTime.max())]
        r["gate_unnormalised"] = dict(net_usd=float(te.Pnl[pb >= 0.45].sum()), n=int((pb >= 0.45).sum()))
        out[u] = r; show(u + " OOS", r); print(r["auc"]); print(pd.DataFrame(r["discrete"]).to_string())
    a, p = out["U1"]["diffs"]["C_size - A_smc"]["meanR"], out["U1"]["random"]["C_size"]["p_meanR"]
    out["verdict"] = dict(ci_above_zero=a["CI95"][0] > 0, permutation_p=p, walkforward_positive=cfg["U1"]["walkforward_positive"],
                          ml_helps=bool(a["CI95"][0] > 0 and p < 0.05 and cfg["U1"]["walkforward_positive"]))
    print(out["verdict"]); json.dump(out, open(RES, "w"), indent=1)


def show(title, r):
    print("\n==", title)
    print(pd.DataFrame({k: {**{m: v[m] for m in ("n_trades", "net_usd", "PF", "meanR", "maxDD_usd", "raw_mean_weight", "rel_risk_exposure")},
                            "net_CI": np.round(v["CI95"]["net_usd"], 0), "PF_CI": np.round(v["CI95"]["PF"], 3), "meanR_CI": np.round(v["CI95"]["meanR"], 3)}
                        for k, v in r["arms"].items()}).T.to_string())
    for k, v in r["diffs"].items(): print(f"  {k:32s} dMeanR {v['meanR']['delta']:+.4f} {np.round(v['meanR']['CI95'], 4)}  dNet {v['net_usd']['delta']:+.0f} {np.round(v['net_usd']['CI95'], 0)}  dPF {v['PF']['delta']:+.3f} {np.round(v['PF']['CI95'], 3)}")
    for k, v in r["random"].items(): print("  random", k, {a: np.round(b, 4).tolist() for a, b in v.items()})


if __name__ == "__main__":
    {"select": select, "oos": oos}[sys.argv[1]]()
