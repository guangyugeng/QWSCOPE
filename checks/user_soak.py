"""Exercise cache expiry on a real clock, using only local fixtures and a temporary DB."""
import argparse
import json
import os
import resource
import sys
import time
from unittest.mock import patch

sys.path.insert(0, os.getcwd())
from test_server import API


def observe(api, minutes, interval):
    api.post("doc", dict(kind="知识库", name="日报", body="合并每日计划"), 1)
    start = time.monotonic()
    earliest = latest = 0
    with patch("server.generate", return_value=("模拟响应", 18)) as model:
        while True:
            elapsed = time.monotonic() - start
            assert "合并每日计划" in api.execute("检索", "日报")["output"]
            before = time.time()
            job = api.execute("模型", "固定问题", context_mode="single", cache=True)
            after = time.time()
            assert job["status"] == "done" and job["output"].strip() == "模拟响应"
            hit = job["usage"]["hits"]
            if before >= latest:
                assert hit == 0, "expired or missing entry reused"
            elif after < earliest:
                assert hit == 1, "unexpected early eviction"
            if not hit:
                earliest, latest = before + 3600, after + 3600
            print(json.dumps(dict(elapsed_s=round(elapsed, 1), hit=hit,
                                  calls=model.call_count, cpu_s=round(time.process_time(), 3),
                                  peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)),
                  flush=True)
            if elapsed >= minutes * 60:
                break
            time.sleep(min(interval, max(0, minutes * 60 - (time.monotonic() - start))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=int, default=70)
    parser.add_argument("--interval", type=int, default=300, help="sample period in seconds")
    options = parser.parse_args()
    if options.minutes < 0 or options.interval < 1:
        parser.error("invalid observation period")
    api = API()
    api.setUp()
    try:
        observe(api, options.minutes, options.interval)
    finally:
        api.tearDown()
