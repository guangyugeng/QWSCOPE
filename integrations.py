"""Native local memory retrieval, grading, and private AgentLoop control plane."""

import asyncio, os
from urllib.parse import urlsplit
from offline import endpoint


def recall(records, query, limit=5):
    # Rebuild entirely from the authenticated user's records. Do not share files
    # or unpickle indexes between tenants.
    from reme.components.keyword_index.bm25_index import BM25Index
    from reme.components.tokenizer import RegexTokenizer

    async def search():
        if not records:
            return []
        index = BM25Index()
        index.tokenizer = RegexTokenizer(filter_stopwords=False)
        await index.add_docs(
            {str(i): x["name"] + " " + x["body"] for i, x in enumerate(records)}
        )
        ranks = await index.retrieve(query, limit=limit)
        return [
            dict(records[int(i)], score=round(float(score), 5))
            for i, score in ranks.items()
            if score > 0
        ]

    return asyncio.run(search())


def grade(actual, expected, method="exact_match"):
    from openjudge.graders.text.string_match import StringMatchGrader

    if not expected.strip() or method not in (
        "exact_match",
        "char_overlap",
        "word_overlap",
    ):
        raise ValueError("invalid test")
    grader = StringMatchGrader(algorithm=method, case_sensitive=True)
    result = asyncio.run(
        grader.aevaluate(response=actual.strip(), reference_response=expected.strip())
    )
    if not hasattr(result, "score"):
        raise RuntimeError("OpenJudge failed")
    return dict(
        engine="OpenJudge",
        algorithm=method,
        score=float(result.score),
        passed=result.score == 1,
    )


def agentloop_client(cfg):
    from alibabacloud_agentloop20260520.client import Client
    from alibabacloud_tea_openapi.utils_models import Config

    if cfg.get("privateVerified") is not True:
        raise PermissionError("unverified")
    url = cfg["url"]
    endpoint(url)
    parts = urlsplit(url)
    if parts.path not in ("", "/"):
        raise ValueError("endpoint root required")
    ak, secret = os.environ[cfg["idEnv"]], os.environ[cfg["secretEnv"]]
    if not ak or not secret:
        raise ValueError()
    return Client(
        Config(
            endpoint=parts.netloc,
            ca=cfg.get("ca"),
            protocol="HTTPS",
            region_id=cfg["region"],
            access_key_id=ak,
            access_key_secret=secret,
            connect_timeout=4000,
            read_timeout=20000,
        )
    )


def remote_run(service, key, body, run_id=None):
    from alibabacloud_agentloop20260520 import models

    client = agentloop_client(service)
    base = (service["workspace"], service["task"])
    if not run_id:
        if not isinstance(body, dict):
            raise ValueError("RSI input JSON object required")
        task = client.get_optimize_task(*base, models.GetOptimizeTaskRequest()).body
        if task.type != "RSIOptimize":
            raise ValueError("expected RSIOptimize")
        run_id = client.create_optimize_run(
            *base,
            models.CreateOptimizeRunRequest(input=body, preview=True, client_token=key),
        ).body.optimize_run_id
        if not run_id:
            raise RuntimeError("missing run ID")
        return dict(
            run=run_id,
            task=base[1],
            workspace=base[0],
            status="Submitted",
            preview=True,
        )
    state = client.get_optimize_run(*base, run_id, models.GetOptimizeRunRequest()).body
    if state.optimize_run_id != run_id or state.optimize_task_name != base[1]:
        raise ValueError("run mismatch")
    return dict(
        run=run_id,
        task=base[1],
        workspace=base[0],
        status=state.status,
        stage=state.current_stage,
        error=state.error_code,
        preview=True,
        progress=state.progress,
        extra=state.extra,
    )
