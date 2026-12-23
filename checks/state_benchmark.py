"""From a project root, use its server and disposable test DB. No model required."""
import gc
import json
import os
import statistics
import sys
import time
import tracemalloc

sys.path.insert(0, os.getcwd())
import server
from test_server import API


def measure(api, path, validate):
    def fetch():
        resp = api.client.get("/api/" + path, headers=api.headers[1])
        assert resp.status_code == 200
        return resp

    validate(fetch().json())
    times = []
    for _ in range(11):
        start = time.perf_counter()
        result = fetch()
        times.append((time.perf_counter() - start) * 1000)
    # Profile a separate request so memory instrumentation does not bias latency.
    gc.collect()
    tracemalloc.start()
    resp = fetch()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(resp.content) == len(result.content)
    return dict(bytes=len(resp.content), median_ms=round(statistics.median(times), 2),
                python_peak_kib=peak // 1024)


def run(api):
    with server.db(True) as c:
        c.executemany("insert into docs values(?,?,?,?,?,?)",
                      ((server.uid(), "a", "b", "知识库", str(i), "文档" * 2000)
                       for i in range(500)))
    def full(data):
        assert len(data["docs"]) == 500 and len(data["docs"][0]["body"]) == 4000

    def summary(data):
        assert not data["docs"] and len(data["sessions"]) == 1

    def page(data):
        assert len(data["items"]) == 30 and data["before"]
        assert all(len(row["preview"]) == 100 and "body" not in row for row in data["items"])

    print("full", json.dumps(measure(api, "state", full)))
    if hasattr(server, "document_page"):
        print("home", json.dumps(measure(api, "state?summary=true&choices=skills&timers=false", summary)))
        print("page", json.dumps(measure(api, "docs?kind=知识库", page)))
    for text in ("文档", "文档缺"):
        visits, times = [], []
        with server.db() as c:
            for _ in range(11):
                seen = 0

                def documents():
                    nonlocal seen
                    for row in server.local_context(c, "a", "b", "知识库"):
                        seen += 1
                        yield row

                start = time.perf_counter()
                rows = server.top_matches(text, documents(), [])
                times.append((time.perf_counter() - start) * 1000)
                assert [x["name"] for x in rows] == [str(i) for i in range(499, 494, -1)]
                visits.append(seen)
        print(text, "rows", max(visits), "median_ms", round(statistics.median(times), 3))

    # Isolate the activity-list cost from the document payload.
    with server.db(True) as c:
        c.execute("delete from docs")
        c.executemany(
            """insert into jobs values(?,?,?,?,?,'done',?,?,'完成',1,0,'')""",
            ((server.uid(), "a", "b" if i < 120 else "other", api.sid,
              '{"kind":"检索"}', i, i) for i in range(10120)),
        )

    def recent(data):
        assert data["totals"]["n"] == 120 and len(data["jobs"]) == 100
        assert [x["created"] for x in data["jobs"]] == list(range(119, 19, -1))

    print("member", json.dumps(measure(api, "state", recent)))


if __name__ == "__main__":
    api = API()
    api.setUp()
    try:
        run(api)
    finally:
        api.tearDown()
