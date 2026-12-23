"""Offline replay through HTTPX JSON serialization. No real model or GPU measurements."""
import os

# The application constructs its trace exporter at import time. A replay must
# never inherit a deployment's collector destination.
if __name__ == "__main__":
    os.environ.pop("AGENTOPS_OTLP_URL", None)

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from statistics import median
from threading import Lock
from time import perf_counter, process_time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import server
import test_token_economy


def scenario(personal, unique=4, repeats=4, *, workers=1, document=False,
             optimize=True, mixed=False):
    case = test_token_economy.Economy()
    case.setUp()
    sent = []
    lock = Lock()
    jobs = unique * repeats

    def gateway(request):
        case.assertEqual(request.url.path, "/v1/chat/completions")
        body = json.loads(request.content)
        case.assertEqual(body["model"], "qa")
        prompt = body["messages"][0]["content"]
        case.assertEqual(body["max_tokens"], 192)
        with lock:
            sent.append((len(request.content), len(prompt.encode())))
            index = len(sent)
        if document:
            case.assertIn("单位为箱", prompt)
        result = test_token_economy.reply()
        if mixed:
            # Fail after reporting usage, omit usage, truncate, then succeed.
            if index == 1:
                result = dict(test_token_economy.reply(total=11), choices=[])
            elif index == 2:
                del result["usage"]
            elif index == 3:
                result = test_token_economy.reply("length", 21)
        return httpx.Response(200, json=result)

    try:
        # Same output cap in both document arms, same model and data.
        case.save(action="block", optimize=optimize, personal_cache=personal, output=192,
                  simple_output=192, cache_seconds=300, focus_excerpt=True,
                  retrieval=256, duplicate_guard=False, loop_guard=False)
        if document:
            case.post("doc", dict(kind="知识库", name="物料手册",
                                  body="背景材料。" * 600 + "库存单位为箱。"), 1)
        client = partial(httpx.Client, transport=httpx.MockTransport(gateway))
        with patch("adapters.httpx", SimpleNamespace(Client=client)):
            start, cpu = perf_counter(), process_time()
            ids = [case.fresh(text=f"查询物料 {index:04d} 的库存单位")
                   for _ in range(repeats) for index in range(unique)]
            if workers == 1:
                for _ in ids:
                    case.assertTrue(server.work())
            else:
                with ThreadPoolExecutor(workers) as pool:
                    futures = [pool.submit(server.work) for _ in ids]
                    for future in futures:
                        case.assertTrue(future.result(timeout=30))
            results = [case.get("job/" + key, 1) for key in ids]
            elapsed_ms = (perf_counter() - start) * 1000
            cpu_ms = (process_time() - cpu) * 1000
        stats = case.stats()
        expected = 4 if mixed else unique if personal else jobs
        known = 11 + 21 + 36 if mixed else expected * 36
        case.assertEqual(len(sent), expected)
        case.assertEqual(stats["hits"], jobs - expected)
        case.assertEqual(stats["tokens"], known)
        case.assertEqual(stats["avoided"], (jobs - expected) * 36)
        case.assertEqual((stats["failures"], stats["missing"], stats["truncated"]),
                         (int(mixed),)*3)
        case.assertEqual(sum(j["used"] or 0 for j in results), known)
        for i, job in enumerate(results):
            if mixed and i == 0:
                case.assertEqual(job["status"], "error")
            else:
                case.assertEqual(job["status"], "done")
                case.assertEqual(job["output"].strip(), "checked")
        return dict(jobs=jobs, workers=workers, calls=len(sent), hits=stats["hits"],
                    request_body_bytes=sum(n for n,_ in sent),
                    prompt_bytes=sum(n for _,n in sent), synthetic_known_tokens=stats["tokens"],
                    synthetic_avoided=stats["avoided"], missing=stats["missing"],
                    failures=stats["failures"], truncated=stats["truncated"],
                    elapsed_ms=elapsed_ms, cpu_ms=cpu_ms)
    finally:
        case.tearDown()


def replay(rounds):
    cases = {
        "session_only": dict(personal=False),
        "personal": dict(personal=True),
        "unique_session": dict(personal=False, unique=16, repeats=1),
        "unique_personal": dict(personal=True, unique=16, repeats=1),
        "burst_session": dict(personal=False, unique=1, repeats=16, workers=3),
        "burst_personal": dict(personal=True, unique=1, repeats=16, workers=3),
        "doc_full": dict(personal=False, document=True, optimize=False, unique=4, repeats=1),
        "doc_focus": dict(personal=False, document=True, unique=4, repeats=1),
        "mixed": dict(personal=True, unique=1, repeats=8, mixed=True),
    }
    samples = {name: [] for name in cases}
    scenario(False, 1, 1)  # Exclude one warm-up from all timings.
    for i in range(rounds):
        for name in (reversed(cases) if i % 2 else cases):
            samples[name].append(scenario(**cases[name]))
    results = {}
    for name, rows in samples.items():
        times = {k: round(median(row.pop(k) for row in rows), 2)
                 for k in ("elapsed_ms", "cpu_ms")}
        if any(row != rows[0] for row in rows):
            raise RuntimeError("inconsistent counters for " + name)
        results[name] = dict(rows[0], **times)
    return dict(simulation="HTTPX MockTransport, synthetic usage, no GPU",
                median_rounds=rounds, results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    print(json.dumps(replay(args.rounds), indent=2))
