import io
import json
import os
import subprocess
import sys

import pytest
from test_local_business import exercise

from gnomon.cli import main
from gnomon.mcp_server import MAX_REQUEST_BYTES, serve
from gnomon.publisher import demo, refresh
from gnomon.reader import Reader


def test_publication_excludes_unrelated_files(tmp_path, capsys):
    root = tmp_path / "shop"
    demo(root)
    refresh(root)
    folder = root / "public"
    (folder / "payroll.csv").write_text("confidential")
    assert main(["config", str(root), "--docker"]) == 2
    assert "confidential" not in capsys.readouterr().out
    assert refresh(root)["status"] == "withheld"
    assert (
        Reader(folder / "latest.json").call("gnomon_metrics", {})["status"]
        == "withheld"
    )


def test_unsafe_mount(tmp_path):
    root = tmp_path / "shop"
    demo(root)
    (root / "public").symlink_to(tmp_path, target_is_directory=True)
    assert refresh(root)["status"] == "withheld"
    assert not (tmp_path / "latest.json").exists()


def test_malformed_requests_recover(tmp_path):
    requests = [
        "{",
        "x" * (MAX_REQUEST_BYTES + 1),
        json.dumps({"method": "ping", "id": 1}),
    ]
    stream = io.StringIO()
    serve(
        io.StringIO("\n".join(requests) + "\n"),
        stream,
        session=Reader(tmp_path / "unused"),
    )
    a, b, c = map(json.loads, stream.getvalue().splitlines())
    assert a["error"]["code"] == -32700
    assert b["error"]["code"] == -32600
    assert c["result"] == {}


def test_no_publisher_in_reader_process():
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import gnomon.mcp_server,sys; assert not {'gnomon.publisher','gnomon.analysis','sqlite3'} & sys.modules.keys()",
        ],
        check=True,
    )


@pytest.mark.parametrize("removed", ["connect", "infer", "ledger", "python", "mcp"])
def test_no_legacy_commands(removed):
    with pytest.raises(SystemExit) as exc:
        main([removed])
    assert exc.value.code == 2


@pytest.mark.skipif(
    os.getenv("GNOMON_DOCKER") != "1", reason="requires local reader image"
)
def test_container(tmp_path, capsys):
    root = tmp_path / "shop"
    demo(root)
    refresh(root)
    assert main(["config", str(root), "--docker"]) == 0
    settings = json.loads(capsys.readouterr().out)["mcpServers"]["gnomon-business"]
    assert "--network=none" in settings["args"]
    assert "--read-only" in settings["args"]
    exercise(settings)
    subprocess.run(
        [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "--network=none",
            "--entrypoint",
            "python",
            "gnomon-reader:2",
            "-Ic",
            "import gnomon,pkgutil; assert {m.name for m in pkgutil.iter_modules(gnomon.__path__)}=={'mcp_server','reader'}",
        ],
        check=True,
    )


def test_failed_refresh_and_recovery_in_same_reader(tmp_path):
    root = tmp_path / "shop"
    demo(root)
    refresh(root)
    session = Reader(root / "public/latest.json")

    def query():
        return session.call("gnomon_investigate", {"metric": "revenue"})

    before = query()
    source = root / "stores.csv"
    original = source.read_bytes()
    source.write_bytes(original.splitlines(keepends=True)[0])
    refresh(root)
    held = query()
    assert held["reason"] == "incomplete_history" and "comparison" not in held
    source.write_bytes(original)
    refresh(root)
    assert query()["comparison"] == before["comparison"]
    assert query()["receipt"] != before["receipt"]


def test_folds_score_weekly_totals_on_unseen_weeks():
    from decimal import Decimal

    from gnomon.analysis import forecast

    # Weekly totals are 0 for the first seven weeks and 700 in the last.
    answer = forecast([Decimal(0)] * 49 + [Decimal(100)] * 7)
    assert answer["weekly_total_mae"] == {"weekly_repeat": 175, "expanding_mean": 175}
    assert answer["next_7_days_total"] == 700
    answer = forecast([Decimal(x) for x in [0, 100] * 4 for _ in range(7)])
    assert answer["model"] == "expanding_mean"
    assert answer["next_7_days_total"] == 350
