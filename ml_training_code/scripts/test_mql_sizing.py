"""Compile the pure sizing functions of MetaModel.mqh with g++ (through a tiny shim) and compare them with Python.
Checks arithmetic and lot rounding only. It is NOT an MQL5 compile and does not cover the rest of the EA."""
import os, re, subprocess, sys, tempfile
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "..", "..", "Include", "KNARES", "MetaModel.mqh"), encoding="utf-8").read()


def func(name):
    i = src.index(f"double {name}("); return src[i:src.index("\n}\n", i) + 3]


MU, SD = (float(re.search(rf"#define {n} +([\d.]+)", src).group(1)) for n in ("ML_PROB_MEAN", "ML_PROB_SD"))
cpp = """#include <cmath>
#include <algorithm>
#include <cstdio>
double MathMax(double a,double b){return std::max(a,b);} double MathMin(double a,double b){return std::min(a,b);}
double MathFloor(double a){return std::floor(a);} double NormalizeDouble(double a,int d){double k=std::pow(10,d);return std::round(a*k)/k;}
double MLSizeSlope=0.25, MLSizeBand=0.5;
""" + f"#define ML_PROB_MEAN {MU}\n#define ML_PROB_SD {SD}\n" + func("MLSizeWeight") + func("MLSizeRound") + """
int main(){double p,b; while(scanf("%lf %lf",&p,&b)==2){double w=MLSizeWeight(p);printf("%.12f %.8f\\n",w,MLSizeRound(b*w,0.01,0.01,0.40));}}"""
P = np.r_[-1, np.linspace(0, 1, 2001)]; B = (0.01, 0.02, 0.04, 0.10, 0.40)
with tempfile.TemporaryDirectory() as t:
    open(t + "/a.cpp", "w").write(cpp); subprocess.run(["g++", "-O1", "-o", t + "/a", t + "/a.cpp"], check=True)
    r = subprocess.run([t + "/a"], input="\n".join(f"{p:.17g} {b}" for b in B for p in P), capture_output=True, text=True, check=True).stdout
got = np.array([l.split() for l in r.splitlines()], float)
pp, bb = np.tile(P, len(B)), np.repeat(B, len(P))
w = np.where(pp < 0, 1.0, np.clip(1 + 0.25 * (pp - MU) / SD, 0.5, 1.5))
lots = np.clip(np.floor(bb * w / 0.01 + 0.5 + 1e-9) * 0.01, 0.01, 0.40)
assert np.abs(got[:, 0] - w).max() < 1e-9 and np.abs(got[:, 1] - lots).max() < 1e-7
assert got[:, 1].min() >= 0.01 and got[:, 1].max() <= 0.40
print("OK", len(got), "cases;", {b: sorted({round(float(x), 2) for x in got[bb == b, 1]})[:12] for b in B})
