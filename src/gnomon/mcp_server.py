"""Bounded stdio transport for the four read-only summary tools."""

import json
import math
import sys
from decimal import Decimal
from pathlib import Path
from typing import TextIO

from . import __version__
from .reader import Reader

PROTOCOL_VERSION = "2025-06-18"
MAX_REQUEST_BYTES = 1024 * 1024


def _handle(message, *, session):
    method = message["method"]
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "gnomon", "version": __version__},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": session.tools()}
    if method == "tools/call":
        params = message.get("params") or {}
        payload = session.call(params.get("name"), params.get("arguments", {}))
        return {
            "structuredContent": payload,
            "content": [{"type": "text", "text": json.dumps(payload, allow_nan=False)}],
            "isError": payload.get("status") == "unscored",
        }
    return None


def _bounded_lines(stream):
    # TextIO bounds decoded characters; the extra UTF-8 check enforces bytes.
    # Caller-provided iterators already own their strings; do not claim to bound
    # their allocation. Oversized physical lines are drained before the next RPC.
    reader = getattr(stream, "buffer", stream)
    sentinel = b"" if reader is not stream else ""
    chunks = (
        iter(lambda: reader.readline(MAX_REQUEST_BYTES + 1), sentinel)
        if hasattr(reader, "readline")
        else iter(reader)
    )
    discarding = False
    for chunk in chunks:
        newline = chunk.endswith(b"\n" if isinstance(chunk, bytes) else "\n")
        if discarding:
            discarding = not newline
            continue
        try:
            raw = chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
            size = len(raw)
        except UnicodeEncodeError:
            size = MAX_REQUEST_BYTES + 1
        if size > MAX_REQUEST_BYTES:
            discarding = hasattr(reader, "readline") and not newline
            yield None
        else:
            try:
                yield raw.decode("utf-8")
            except UnicodeDecodeError:
                yield None


def serve(
    stdin: TextIO | None = None, stdout: TextIO | None = None, *, session: Reader
) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    print("gnomon mcp server listening on stdio", file=sys.stderr)
    for line in _bounded_lines(stdin):
        if line is None:
            _write(
                stdout,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32600,
                        "message": "Request exceeds the input byte limit or is not valid UTF-8.",
                    },
                },
            )
            continue
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(
                line,
                parse_constant=lambda _: (_ for _ in ()).throw(
                    ValueError("nonfinite JSON")
                ),
            )
            json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
            # Preserve the literal decimal claim, including at tolerance boundaries.
            if isinstance(message, dict) and message.get("method") == "tools/call":
                message["params"] = json.loads(line, parse_float=Decimal).get("params")
        except (ValueError, UnicodeError, RecursionError):
            _write(
                stdout,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Invalid JSON request."},
                },
            )
            continue
        if not isinstance(message, dict):
            _write(
                stdout,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32600,
                        "message": "Request must be an object; batching is unsupported.",
                    },
                },
            )
            continue
        message_id = message.get("id")
        if (
            type(message_id) not in (str, int, float, type(None))
            or (isinstance(message_id, float) and not math.isfinite(message_id))
            or len(str(message_id).encode("utf-8")) > 256
        ):
            _write(
                stdout,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {
                        "code": -32600,
                        "message": "Invalid or oversized request ID.",
                    },
                },
            )
            continue
        method = message.get("method")
        if (
            not isinstance(method, str)
            or len(method.encode("utf-8")) > 256
            or (
                message.get("params") is not None
                and not isinstance(message["params"], dict)
            )
        ):
            _write(
                stdout,
                {
                    "jsonrpc": "2.0",
                    "id": message_id,
                    "error": {
                        "code": -32600,
                        "message": "Invalid method or parameters.",
                    },
                },
            )
            continue
        if method.startswith("notifications/"):
            continue
        try:
            result = _handle(message, session=session)
        except (ValueError, TypeError, KeyError, RecursionError):
            result = None
            if message_id is not None:
                _write(
                    stdout,
                    {
                        "jsonrpc": "2.0",
                        "id": message_id,
                        "error": {
                            "code": -32603,
                            "message": "Internal protocol error.",
                        },
                    },
                )
                continue
        if message_id is None:
            continue
        if result is None:
            _write(
                stdout,
                {
                    "jsonrpc": "2.0",
                    "id": message_id,
                    "error": {"code": -32601, "message": "Method not found"},
                },
            )
        else:
            _write(stdout, {"jsonrpc": "2.0", "id": message_id, "result": result})
    return 0


def _write(stdout: TextIO, message: dict[str, object]) -> None:
    stdout.write(
        json.dumps(message, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        + "\n"
    )
    stdout.flush()


if __name__ == "__main__":
    raise SystemExit(serve(session=Reader(Path(sys.argv[1]))))
