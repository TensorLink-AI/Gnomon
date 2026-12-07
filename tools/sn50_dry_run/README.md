# SN50 1h dry run (Gnomon as an autonomous miner, nothing submitted)

Runs on the research pod next to a checkout of `TensorLink-AI/sn50-miner` (`repo/`) and its state
(`state/data.db` prices, `state/field.db` public field forecasts) plus a read-only copy of the live
miner's `shadow.db` (`gn/shadow_copy.db`: the Ephemeris forecasts it logs every round and each arm's
field credit per block). No credentials, no Ephemeris calls.

1. `fetch1h.py DAY0 DAY1` - extend the field DB from SN50's public bucket; UID 116's own rows go to pot `1h116`.
2. `gn_episodes.py` - one episode per (asset, round): features at T, every arm's per-row SN50 log-score loss, binned counts.
3. `gn_run.py` - walk forward; `gnomon.sn50_miner.SN50Policy` picks an arm per round (credit gate + episodic memory).
4. `gn_eval.py BLOCK` - SIMULATED field credit (2.7 validator) for Gnomon, baselines (credit leader, selector leader, fixed timestral|lagfix*0.9) and UID 116, and what Gnomon adds once UID 116 is in. `run_evals.sh` queues the 9 blocks, at most 2 at a time.
