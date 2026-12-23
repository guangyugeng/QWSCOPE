"""Run from the candidate or baseline root with its offline Python environment."""
import json
import os
import resource
import statistics
import sys
import time
from unittest.mock import patch

sys.path.insert(0, os.getcwd())
from test_server import API


def benchmark(api):
    for i in range(180):
        api.post("doc", dict(name=f"项目{i}", kind="知识库",
                             body="按周汇总审批进度与成本。" * 280), 1)
    query = "项目进度汇总审批计划按周成本"
    start = time.perf_counter()
    first = api.execute("检索", query)
    assert first["status"] == "done"
    result = dict(first_ms=round((time.perf_counter() - start) * 1000, 2),
                  process_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  reme_imported="reme" in sys.modules)
    timings = []
    for _ in range(10):
        job = api.execute("检索", query)
        assert job["status"] == "done" and "项目179" in job["output"]
        timings.append(next(t["ms"] for t in job["trace"] if t["layer"] == "Knowledge"))
    result["matching_median_ms"] = round(statistics.median(timings), 2)
    for mode in ("conversation", "single"):
        api.sid = api.post("session", {}, 1)["id"]
        with patch("server.generate", return_value=("示例结果", 20)) as model:
            jobs = [api.execute("模型", query, cache=True, context_mode=mode)
                    for _ in range(4)]
            assert all(j["status"] == "done" for j in jobs)
            result[mode] = dict(
                fixture_calls=model.call_count,
                prompt_bytes=sum(len(c.args[-1].encode()) for c in model.call_args_list),
                mode_supported="context_mode" in json.loads(jobs[0]["body"]),
            )
    return result


if __name__ == "__main__":
    api = API()
    api.setUp()
    try:
        print(json.dumps(benchmark(api), indent=2))
    finally:
        api.tearDown()
