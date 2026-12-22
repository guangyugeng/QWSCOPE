"""AgentLoop Local Gym adapter for a trusted staging bridge."""

import os, sys, json, urllib.request
from pathlib import Path


def invoke(data):
    from offline import enforce, check_host
    from urllib.parse import urlsplit

    enforce()
    parsed = urlsplit(os.environ["GYM_CHAT_URL"])
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
    ):
        raise ValueError()
    check_host(parsed.hostname)
    parent = data["control"]["traceparent"]
    req = urllib.request.Request(
        os.environ["GYM_CHAT_URL"],
        data=json.dumps(data["input"]).encode(),
        headers={"Content-Type": "application/json", "traceparent": parent},
    )
    with urllib.request.urlopen(req, timeout=120) as response:
        row = json.load(response)
    trace = row["trace_id"]
    if not trace or trace != parent.split("-")[1]:
        raise ValueError("trace mismatch")
    return dict(status="success", actual_trace_id=trace, output=row["answer"])


if __name__ == "__main__":
    data = json.loads(sys.stdin.readline())
    try:
        result = invoke(data)
    except Exception as exc:
        result = dict(
            status="failed",
            actual_trace_id="",
            error="script_reported_failure",
            output=type(exc).__name__,
        )
    Path(data["control"]["result_file"]).write_text(json.dumps(result), encoding="utf8")
