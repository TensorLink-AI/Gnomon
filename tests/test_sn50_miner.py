"""SN50 miner policy: credit gates the arms, episodic memory picks by regime, point-in-time, abstains."""

import random

import pytest

from gnomon.sn50_miner import SN50Policy

ARMS = ["calm|clamp", "hot|t5", "base|lagfix"]
ASSETS = ["BTC", "ETH"]


def _feats(vr, rng=None):
    j = (lambda s: rng.gauss(0, s)) if rng else (lambda s: 0.0)
    return {"volatility_ratio": vr, "context:vr180": vr + j(0.1), "context:ret60z": j(1.0),
            "context:absret15z": vr + j(0.3), "context:dvol": 50.0 + j(5.0), "context:hour_sin": j(0.7),
            "context:hour_cos": j(0.7)}


def _policy(n=400, seed=0):
    rng = random.Random(seed)
    pol = SN50Policy(ARMS, "base|lagfix", ASSETS)
    for i in range(n):
        vr = rng.uniform(0.5, 0.9) if rng.random() < 0.5 else rng.uniform(1.5, 1.9)
        hot = vr > 1.2
        losses = {"base|lagfix": 3.0, "calm|clamp": 2.8 if not hot else 3.6, "hot|t5": 2.7 if hot else 3.4}
        T = 1_000_000 + i * 900
        pol.add_episode(ASSETS[i % 2], T, _feats(vr, rng), losses, T + 3720)
    return pol


def test_memory_picks_the_arm_that_wins_in_this_regime():
    pol = _policy()
    T = 1_000_000 + 500 * 900
    assert pol.choose("BTC", T, _feats(1.7))[0] == "hot|t5"
    assert pol.choose("BTC", T, _feats(0.65))[0] == "calm|clamp"


def test_only_matured_episodes_are_used():
    pol = _policy()
    arm, info = pol.choose("BTC", 1_000_000 + 2 * 900, _feats(1.7))
    assert info["n_episodes"] <= 1 and info.get("abstain") == "thin_memory" and arm == "base|lagfix"


def test_credit_gate_excludes_arms_the_field_does_not_pay_for():
    pol = _policy()
    T = 1_000_000 + 500 * 900
    pol.add_block_credit(T - 50 * 3600, {"hot|t5": -2.0, "calm|clamp": 1.0, "base|lagfix": 0.5}, T - 1)
    pol.gate_k = 2
    arm, info = pol.choose("BTC", T, _feats(1.7))
    assert "hot|t5" not in info["eligible"] and arm != "hot|t5"


def test_credit_published_after_T_is_ignored():
    pol = _policy()
    T = 1_000_000 + 500 * 900
    pol.add_block_credit(T - 50 * 3600, {"hot|t5": -2.0, "calm|clamp": 1.0, "base|lagfix": 0.5}, T + 1)
    pol.gate_k = 2
    assert pol.choose("BTC", T, _feats(1.7))[0] == "hot|t5"


def test_unfamiliar_state_abstains_to_the_credit_leader():
    pol = _policy()
    T = 1_000_000 + 500 * 900
    pol.add_block_credit(T - 50 * 3600, {"hot|t5": 0.1, "calm|clamp": 1.0, "base|lagfix": 0.5}, T - 1)
    far = _feats(40.0) | {"context:dvol": 400.0, "context:ret60z": 30.0}
    arm, info = pol.choose("BTC", T, far)
    assert info.get("abstain") == "unfamiliar_state" and arm == "calm|clamp"


def test_default_must_be_a_candidate():
    with pytest.raises(ValueError):
        SN50Policy(ARMS, "nope", ASSETS)
