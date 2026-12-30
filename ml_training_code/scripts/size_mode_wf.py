"""Supplement (pre-2024-09-18 ONLY, not in the original plan): the EA ships ONE model (KNARES_Meta.onnx, LR trained on M5) for both
Gate and Size, while the evaluated arm C used the M15 model chosen by the plan. Same purged folds, model re-fitted per fold."""
import json, os
import numpy as np
from smc_ml_eval import OUTD, boot, boot_counts, ci, discrete, pre_data, stats, walkforward, z_size
o = walkforward(pre_data(), "U1", {"emb": ("LR_C0.05", "M5", "full")}); w = z_size(o, "emb", 0.25, 0.5); one = np.ones(len(o))
cb = boot_counts(o); a, b = boot(w, o, cb), boot(one, o, cb)
r = dict(size=stats(w, o), smc_only=stats(one, o), diff={m: dict(delta=stats(w, o)[m] - stats(one, o)[m], CI95=ci(a[m] - b[m])) for m in a}, discrete=discrete(w, o))
json.dump(r, open(os.path.join(OUTD, "size_mode_embedded_wf.json"), "w"), indent=1); print(json.dumps(r, indent=1))
