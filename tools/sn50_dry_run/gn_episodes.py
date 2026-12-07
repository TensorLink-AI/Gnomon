"""Gnomon dry run, step 1: per-round episodes for the 1h pot (BTC/ETH/SOL/XRP), 11-24 .. 12-05 12:00 UTC.
For every round and every Ephemeris arm|tail the live miner logs (6 models x 7 tails = 42 candidates):
  counts  = the arm's forecast binned like the validator (house sigma, 4 horizons)   -> gn/counts.npz
  loss    = mean over horizons of -ln KT p(realised bin)   (the per-row SN50 log score) -> gn/episodes.json
features known at the decision time (data up to the T-2 candle): volatility_ratio (rv30/rv180), vr180 (rv180 vs
house sigma, as the live 1h switch), ret60z, absret15z, dvol, hour sin/cos. matured_at = T + 62 min."""
import json, math, sqlite3, sys
import numpy as np
sys.path.insert(0, "repo")
from miner import config as C
from miner.data import Store
from miner.forecast import draws
from miner.selector import validator

bx_data, D, DvolSeries = validator()
g = C.COMP["1h"]; hz = g["horizons"]
MODELS = ["m:patchtst-fm-r2", "m:timesfm25", "m:toto2-313m", "m:timestral-209m", "m:tirex2", "m:flowstate-r1"]
TAILS = ["clamp", "t5", "logistic", "t5*0.8", "t5*0.9", "lagfix", "lagfix*0.9"]
CANDS = [f"{m}|{t}" for m in MODELS for t in TAILS]
ASSETS = ["BTC", "ETH", "SOL", "XRP"]
LO, HI = 1795478400, 1796475600                      # 11-24 00:00 .. 12-05 13:00 UTC
store = Store("state/data.db")
sh = sqlite3.connect("gn/shadow_copy.db")
fq = {}
for arm, a, T, p0, q in sh.execute("SELECT arm, asset, T, p0, q FROM fq WHERE pot='1h' AND T>=? AND T<?", (LO, HI)):
    if arm in MODELS and a in ASSETS:
        fq[(arm, a, T)] = (p0, json.loads(q))
dv = {c: DvolSeries(store.dvol_points(c, (LO - 86400) * 1000, (HI + 86400) * 1000)) for c in ("BTC", "ETH")}
px = {a: store.prices(a, LO // 60 - 600, HI // 60 + 90) for a in ASSETS}


def rv(P, m1, n):
    lr = [math.log(P[m] / P[m - 1]) for m in range(m1 - n + 1, m1 + 1) if m in P and m - 1 in P]
    return (math.sqrt(sum(x * x for x in lr) * 60 / len(lr)) if len(lr) >= 0.8 * n else None)


eps, keys, C_all = [], [], []
rounds = sorted({(a, T) for (_, a, T) in fq})
for a, T in rounds:
    if not all((m, a, T) in fq for m in MODELS):
        continue
    P = px[a]; m0 = T // 60
    dvol = dv["ETH" if a == "ETH" else "BTC"].at(T * 1000)
    rm = bx_data.row_meta(P, T, dvol, a)
    if not rm or not P.get(m0) or any(not P.get(m0 + h) for h in hz):
        continue
    s = rm[0]
    kstar = [int(D.zbin(math.log(P[m0 + h] / P[m0]) / (s * math.sqrt(h / 60)))) for h in hz]
    losses, cc = {}, []
    for c in CANDS:
        arm, tail = c.split("|"); p0, q = fq[(arm, a, T)]
        L = np.log(np.clip(draws(q, [0, 1, 2, 3], tail, hmin=hz, lag=g["lag"]), p0 * 1e-3, None) / p0)
        cnt = D.counts_from_logret(L, s, hz); pk = D.kt(cnt)
        losses[c] = float(-np.mean([math.log(pk[i, kstar[i]]) for i in range(len(hz))]))
        cc.append(cnt)
    m1 = m0 - 2
    r180, r30 = rv(P, m1, 180), rv(P, m1, 30)
    feats = {}
    if r180 and r30:
        feats["volatility_ratio"] = r30 / r180
        feats["context:vr180"] = r180 / s
    if P.get(m1) and P.get(m1 - 60):
        feats["context:ret60z"] = math.log(P[m1] / P[m1 - 60]) / s
    if P.get(m1) and P.get(m1 - 15):
        feats["context:absret15z"] = abs(math.log(P[m1] / P[m1 - 15])) / (s * 0.5)
    if dvol is not None and math.isfinite(dvol):
        feats["context:dvol"] = float(dvol)
    hr = (T % 86400) / 3600
    feats["context:hour_sin"], feats["context:hour_cos"] = math.sin(2 * math.pi * hr / 24), math.cos(2 * math.pi * hr / 24)
    eps.append({"asset": a, "T": T, "sigma": s, "kstar": kstar, "features": feats, "losses": losses,
                "matured_at": T + 62 * 60})
    keys.append((a, T)); C_all.append(np.stack(cc))
json.dump({"cands": CANDS, "episodes": eps}, open("gn/episodes.json", "w"))
np.savez_compressed("gn/counts.npz", keys=np.array([f"{a}|{T}" for a, T in keys]), counts=np.stack(C_all).astype(np.uint16))
print("episodes", len(eps), "rounds", len(rounds))
