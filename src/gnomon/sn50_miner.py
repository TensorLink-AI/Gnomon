"""SN50 (Synth) miner policy on Gnomon episodic memory: pick one Ephemeris arm per round, autonomously.

Two kinds of evidence, both strictly point-in-time:

* Episodes (fast proxy). One per (asset, round): features known at the round start T and every
  candidate arm's loss = the SN50 negative log score of that arm's forecast on the round's realised
  outcome (validator bins and KT estimator, mean over the pot's horizons). An episode becomes
  usable once its last horizon has settled (`matured_at`).
* Block credit (authoritative). Each candidate arm's SN50 field credit on a whole 12 h block: its
  Banzhaf value as one more miner against the real field, which is what SN50 pays. Usable only from
  `available_at` (block end + settlement + publication of the field's forecasts, about 39 h after
  the block starts for the 1h pot).

Selection. Credit gates, memory chooses: only the `gate_k` arms with the highest summed field
credit over the blocks published in the last `credit_lookback_s` are eligible (all arms before any
credit is known). Among them, episodic memory (`episodic_memory.episodic_evidence`: k nearest
matured episodes from every asset, similarity-weighted losses relative to the baseline, shrinkage,
pessimistic `confidence_z`) picks the arm with the lowest score. When memory abstains (too few
episodes, or the state is unlike anything remembered) the credit leader is served, or the fixed
default arm when no credit is known yet. Field credit therefore decides *which* arms can be used;
the per-round log score only decides among arms the field already pays for.

Pure standard library; no network. The live miner (signing, submission, Ephemeris calls) is a
separate process that feeds this policy.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .episodic_memory import episodic_evidence, validate_memory

CONTEXT = ["vr180", "ret60z", "absret15z", "dvol", "hour_sin", "hour_cos"]
DEFAULT_MEMORY = {"features": ["volatility_ratio"], "context": CONTEXT, "k": 48, "min_effective_n": 12,
                  "shrinkage": 12, "confidence_z": 0.5, "novelty_threshold": 2.5, "dedupe_seconds": 0}


def iso(ts: int) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).isoformat()


class SN50Policy:
    """Autonomous arm selection for one SN50 pot."""

    def __init__(self, candidates, default, assets, *, memory=None, gate_k=6, credit_lookback_s=3 * 86400):
        if default not in candidates:
            raise ValueError("default must be one of the candidates")
        self.candidates, self.default, self.assets = list(candidates), default, list(assets)
        self.memory = validate_memory(dict(memory or DEFAULT_MEMORY))
        self.gate_k, self.lookback = gate_k, credit_lookback_s
        self.episodes: list[dict] = []          # each with matured_at (unix s)
        self.credits: list[tuple[int, int, dict]] = []   # (b0, available_at, {arm: credit})

    # ------------------------------------------------------------ memory writes
    def add_episode(self, asset, T, features, losses, matured_at):
        """features: {"volatility_ratio": x, "context:<name>": x, ...}; losses: {arm: -log score > 0}."""
        if self.default not in losses:
            return
        self.episodes.append({"series_id": asset, "origin": iso(T), "features": dict(features),
                              "losses": dict(losses), "matured_at": int(matured_at)})

    def add_block_credit(self, b0, credits, available_at):
        self.credits.append((int(b0), int(available_at), dict(credits)))

    # ------------------------------------------------------------ decisions
    def eligible(self, T):
        known = [(b0, c) for b0, avail, c in self.credits if avail <= T and b0 >= T - self.lookback]
        if not known:
            return list(self.candidates), None
        tot = {a: sum(c.get(a, 0.0) for _, c in known) for a in self.candidates}
        ranked = sorted(self.candidates, key=lambda a: -tot[a])
        return ranked[:self.gate_k], ranked[0]

    def choose(self, asset, T, features):
        """(arm, info). Uses only episodes matured by T and credit published by T."""
        pool, leader = self.eligible(T)
        fallback = leader or self.default
        baseline = self.default
        rows = [e for e in self.episodes if e["matured_at"] <= T]
        cands = [a for a in pool if a != baseline]
        policy = {"memory": self.memory, "baseline": baseline, "candidates": cands,
                  "pool": {"series": self.assets}}
        ev = episodic_evidence(rows, policy, asset, features, iso(T))
        scores = ev.get("selection_scores") or ev.get("scores") or {}
        info = {"eligible": pool, "leader": leader, "effective_n": round(ev.get("effective_n", 0.0), 2),
                "novelty": ev.get("novelty"), "n_episodes": len(rows)}
        nov, thr = ev.get("novelty"), self.memory.get("novelty_threshold")
        if not scores or ev.get("effective_n", 0) < self.memory["min_effective_n"]:
            return fallback, {**info, "abstain": "thin_memory"}
        if thr and nov is not None and nov > thr:
            return fallback, {**info, "abstain": "unfamiliar_state"}
        allowed = set(pool) | ({baseline} if baseline in pool or leader is None else set())
        best = min((a for a in scores if a in allowed), key=lambda a: scores[a], default=fallback)
        info["scores"] = {a: round(scores[a], 4) for a in scores if a in allowed}
        return best, info
