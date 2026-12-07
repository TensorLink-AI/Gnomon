"""Gnomon dry run, step 3: SIMULATED SN50 1h field credit per block (2.7 validator, miner field-game code).
Extra players next to the real field (UID 116 is not in the field DB): gnomon (its per-round choices), fixed
(credit leader), sel (live selector's leader), live116 (UID 116's real submitted forecasts from the public data).
Singles: Banzhaf value as one more player (1024 field coalitions, 512 per candidate, as bthp.py).
Pair: on the same field coalitions S, v(S+116+G) - v(S+116) = what Gnomon adds once UID 116 is already in.
Usage: python gn_eval.py BLOCK_INDEX  (0 = 12-01 00:00 UTC ... 8 = 12-05 00:00)"""
import inspect, json, sys, textwrap, time
import numpy as np
sys.path.insert(0, "repo")
from miner import selector as SEL
from miner.data import Store
from miner.field import Field

bx_data, D, _ = SEL.validator()
store = Store("state/data.db"); field = Field("state/field.db"); shadow = SEL.Shadow("gn/shadow_copy.db")
b0 = 1796083200 + int(sys.argv[1]) * 43200
z = np.load("gn/counts.npz"); KEYS = {k: i for i, k in enumerate(z["keys"])}; CNT = z["counts"]
CANDS = json.load(open("gn/episodes.json"))["cands"]; CI = {c: j for j, c in enumerate(CANDS)}
CH = json.load(open("gn/choices.json"))
EXTRA = {}
for key, ch in CH.items():
    i = KEYS.get(key)
    if i is None:
        continue
    a, T = key.split("|"); T = int(T)
    for n in ("gnomon", "fixed", "sel"):
        EXTRA[(n + "|x", a, T)] = CNT[i, CI[ch[n]]]
    EXTRA[("default|x", a, T)] = CNT[i, CI["m:timestral-209m|lagfix*0.9"]]
for u, a, T, c in field.db.execute("SELECT uid, asset, T, c FROM fc WHERE pot='1h116' AND T>=? AND T<?", (b0 - SEL.FIT_S, b0 + SEL.BLOCK_S)):
    EXTRA[("live116|x", a, T - T % 900)] = np.frombuffer(c, np.uint16).reshape(4, D.B)

src = textwrap.dedent(inspect.getsource(SEL.build_field_game))
hook = "                    binned[n] = D.counts_from_logret(L, s, hz)\n"
assert hook in src
src = src.replace(hook, hook + """            for n in names:
                e = EXTRA.get((n, asset, T))
                if e is not None:
                    binned[n] = e
""")
ns = dict(vars(SEL)); ns.update(EXTRA=EXTRA); exec(src, ns); build = ns["build_field_game"]


class Pot: name = "1h"


# rounds the game iterates are the shadow DB's fq rounds; all candidates' EXTRA keys use the same (asset, T)
names = ["gnomon|x", "fixed|x", "sel|x", "default|x", "live116|x"]
t0 = time.time(); built = build(Pot, b0, shadow, store, field, ["BTC", "ETH", "SOL", "XRP"], names=names)
if built is None:
    print("no game"); sys.exit()
game, U, uids, nm, rows = built
cr, info = SEL._field_credit(Pot, b0, field, game, U, uids, nm, rows, 512, 0, n_field=1024)

# pair: same antithetic field coalitions as _field_credit (same seed / n_field)
pl = np.asarray(game.players); pos = {int(p): j for j, p in enumerate(pl)}; fmask = pl < U
rng = np.random.default_rng(0); half = (rng.random((512, len(pl))) < 0.5) & fmask[None, :]
S = np.vstack([half, ~half & fmask[None, :]])[:512]
jg, j6 = U + nm.index("gnomon|x"), U + nm.index("live116|x")
pair = {}
if jg in pos and j6 in pos:
    A = S.copy(); A[:, pos[j6]] = True
    B = A.copy(); B[:, pos[jg]] = True
    G = S.copy(); G[:, pos[jg]] = True
    v = game.values(np.vstack([S, A, B, G])); n = len(S)
    vS, vA, vB, vG = v[:n], v[n:2 * n], v[2 * n:3 * n], v[3 * n:]
    pair = {"live116_alone": float((vA - vS).mean()), "gnomon_alone": float((vG - vS).mean()),
            "both": float((vB - vS).mean()), "gnomon_given_116": float((vB - vA).mean()),
            "gnomon_given_116_se": float((vB - vA).std() / np.sqrt(n))}
cov = {n: sum(1 for k in EXTRA if k[0] == n and b0 <= k[2] < b0 + SEL.BLOCK_S) for n in names}
pub = dict(field.db.execute("SELECT uid, credit FROM published WHERE pot='1h' AND b0=?", (b0,)).fetchall())
out = {"b0": b0, "credit": cr, "pair": pair, "info": info, "coverage_block_rounds": cov, "uid116_published": pub.get(116),
       "secs": round(time.time() - t0)}
json.dump(out, open(f"gn/eval_{sys.argv[1]}.json", "w"))
print(time.strftime("%m-%d %H:%M", time.gmtime(b0)), {k: round(v, 3) for k, v in cr.items()}, "| pair", {k: round(v, 3) for k, v in pair.items()},
      "| 116 published", pub.get(116), "| corr %.2f" % info.get("validation_corr", float("nan")), f"| {out['secs']}s", flush=True)
