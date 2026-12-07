"""Gnomon dry run, step 2: walk forward through every 1h round in time order and let Gnomon choose an arm.
Point-in-time: an episode is visible only after it matured (T + 62 min); a block's field credit (the live miner's
selector scores, shadow.db block_credit source field2/field) only from b0 + 39 h (block end + settlement +
public field forecasts). Baselines per round: "fixed" = the arm with the most published field credit over the
last 3 days (the credit leader, no memory); "sel" = the live miner's adaptive selector's leader for that block
(its choice-table reason). Output gn/choices.json."""
import json, re, sqlite3, sys, time
sys.path.insert(0, "gnomon_src")
from gnomon.sn50_miner import SN50Policy

d = json.load(open("gn/episodes.json")); CANDS, eps = d["cands"], d["episodes"]
ASSETS = ["BTC", "ETH", "SOL", "XRP"]; DEFAULT = "m:timestral-209m|lagfix*0.9"
pol = SN50Policy(CANDS, DEFAULT, ASSETS)
sh = sqlite3.connect("gn/shadow_copy.db")
bc = {}
for b0, cand, cr, src in sh.execute("SELECT b0, cand, credit, source FROM block_credit WHERE pot='1h' AND source IN ('field2','field')"):
    if src == "field2" or (b0, cand) not in bc:
        bc[(b0, cand)] = cr
blocks = sorted({b for b, _ in bc})
for b0 in blocks:
    pol.add_block_credit(b0, {c: bc[(b0, c)] for (b, c) in bc if b == b0}, b0 + 39 * 3600)
for e in eps:
    pol.add_episode(e["asset"], e["T"], e["features"], e["losses"], e["matured_at"])
sel_rows = sh.execute("SELECT b0, cand, reason FROM choice WHERE pot='1h' ORDER BY b0").fetchall()


def sel_leader(T):
    best = None
    for b0, cand, reason in sel_rows:
        if b0 <= T:
            m = re.search(r"leader (\S+)", reason or "")
            best = m.group(1) if m else (cand if cand in CANDS else None)
    return best if best in CANDS else None


out, t0 = {}, time.time()
abst = {}
for i, e in enumerate(sorted(eps, key=lambda x: (x["T"], x["asset"]))):
    a, T = e["asset"], e["T"]
    arm, info = pol.choose(a, T, e["features"])
    fixed = pol.eligible(T)[1] or DEFAULT
    sel = sel_leader(T) or DEFAULT
    abst[info.get("abstain", "memory")] = abst.get(info.get("abstain", "memory"), 0) + 1
    out[f"{a}|{T}"] = {"gnomon": arm, "fixed": fixed, "sel": sel, "abstain": info.get("abstain"),
                       "novelty": info.get("novelty"), "eff_n": info.get("effective_n"),
                       "loss": {k: e["losses"][v] for k, v in (("gnomon", arm), ("fixed", fixed), ("sel", sel), ("default", DEFAULT))},
                       "oracle": min(e["losses"].values()), "vr180": e["features"].get("context:vr180")}
    if i % 500 == 0:
        print(i, len(eps), f"{time.time() - t0:.0f}s", abst, flush=True)
json.dump(out, open("gn/choices.json", "w"))
print("DONE", len(out), abst)
