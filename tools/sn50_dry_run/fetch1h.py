"""Extend the pod's 1h field DB for the Gnomon dry run (SN50 public bucket, no credentials).
- pot '1h'    : every counted CORRECT 1h stride row of every miner EXCEPT UID 116, for T > the DB's current max.
- pot '1h116' : UID 116's own rows (our live submissions), for the whole range, so UID 116 can be a player.
Prices (Binance 1m) and DVOL are synced first; published 1h credits refreshed. Usage: python fetch1h.py DAY0 DAY1"""
import gzip, io, json, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import httpx, numpy as np, pyarrow.parquet as pq
sys.path.insert(0, "repo")
from miner import field as F
from miner.data import Store
from miner.field import Field
from miner.selector import validator

HK116 = "5E4RXzo4jt6Tb1YocKbnfy6V9wmwZB5kdZ3Agi9UUrwNjdM1"
ASSETS = ["BTC", "ETH", "SOL", "XRP"]
bx_data, D, DvolSeries = validator()
store = Store("state/data.db"); field = Field("state/field.db"); http = httpx.Client(timeout=60)
d0, d1 = (datetime.fromisoformat(x).replace(tzinfo=timezone.utc) for x in sys.argv[1:3])
lo_min = int(d0.timestamp()) // 60 - 9 * 1440
for a in ASSETS:
    store.sync_prices(a, lo_min, http)
for c in ("BTC", "ETH"):
    store.sync_dvol(c, (int(d0.timestamp()) - 9 * 86400) * 1000, http)
print("published rows", F.sync_published(field), flush=True)
fmax = field.db.execute("SELECT MAX(T) FROM fc WHERE pot='1h'").fetchone()[0] or 0
now = time.time()
dv = {c: DvolSeries(store.dvol_points(c, (int(d0.timestamp()) - 2 * 86400) * 1000, int(now * 1000))) for c in ("BTC", "ETH")}
px = {a: store.prices(a, lo_min, int(now) // 60) for a in ASSETS}
client = httpx.Client(timeout=600)
keys = []
d = d0
while d <= d1:
    keys += [k for k, _ in F._list(client, f"v1/submissions/competition=1h/date={d:%Y-%m-%d}/") if any(f"asset={a}/" in k for a in ASSETS)]
    d += timedelta(days=1)
print(len(keys), "files; field max T", fmax, flush=True)


def one(key):
    for attempt in range(4):
        try:
            raw = client.get(f"{F.BUCKET}/{key}", timeout=600).content
            t = pq.read_table(io.BytesIO(raw), columns=["uid", "hotkey", "asset", "start_time", "counted",
                                                       "format_validation", "body"]).to_pylist()
            break
        except Exception as e:                                   # noqa: BLE001
            err = e; time.sleep(5)
    else:
        return key, [], repr(err)[:100]
    rows = []
    for r in t:
        if not r["counted"] or r["format_validation"] != "CORRECT":
            continue
        T = int(datetime.fromisoformat(r["start_time"]).timestamp())
        if T % 900 >= 60:
            continue
        own = r["hotkey"] == HK116
        if not own and T <= fmax:
            continue
        a = r["asset"]
        rm = bx_data.row_meta(px[a], T, dv["ETH" if a == "ETH" else "BTC"].at(T * 1000), a)
        if not rm:
            continue
        b = r["body"]; b = gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b
        paths = np.array(json.loads(b)["simulation_output"][2:], float)
        rows.append(("1h116" if own else "1h", int(r["uid"]), a, T, D.counts_from_paths(paths, rm[0], "1h").astype(np.uint16).tobytes()))
    return key, rows, None


n = done = 0; t0 = time.time()
with ThreadPoolExecutor(int(__import__('os').environ.get('FETCH_WORKERS', '8'))) as ex:
    for key, rows, err in ex.map(one, keys):
        done += 1
        if err:
            print("FAIL", key, err, flush=True); continue
        field.db.executemany("INSERT OR REPLACE INTO fc VALUES (?,?,?,?,?)", rows); field.db.commit(); n += len(rows)
        if done % 50 == 0:
            print(f"{done}/{len(keys)} files, {n} rows, {time.time() - t0:.0f}s", flush=True)
print("DONE", n, flush=True)
