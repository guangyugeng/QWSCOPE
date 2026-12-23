"""Local retrieval and prompt construction for interactive jobs."""

import heapq
import json
import re
from itertools import chain

MODEL_KINDS = ("模型", "AgentScope", "SOP")


def top_matches(text, documents, memory, limit=5):
    """Keep the original keyword score and newest-first tie order."""
    words = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", text.lower()))
    if not words or limit <= 0:
        return []

    def ranked():
        perfect = 0
        for row in chain(documents, memory):
            content = (row["name"] + row["body"]).lower()
            score = sum(word in content for word in words)
            if score:
                yield score, row
                # Later ties cannot displace earlier rows in this stable ranking.
                if score == len(words):
                    perfect += 1
                    if perfect == limit:
                        return

    return [dict(row) for _, row in heapq.nlargest(limit, ranked(), key=lambda pair: pair[0])]


def local_context(c, tenant, user, kind):
    return c.execute(
        "select name,body from docs where t=? and u=? and kind=? order by rowid desc",
        (tenant, user, kind),
    )


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def bounded_context(skill, memory, matches, limit=6500):
    """Preserve complete instructions and valid JSON. Trim only retrieved text."""
    result = dict(skill=skill, memory=[], knowledge=[])
    remaining = limit - len(encode(result))
    seen = set()
    for group, rows in (("knowledge", matches), ("memory", memory)):
        # Leave space for memory even when the first knowledge document is long.
        reserve = min(2000, remaining // 3) if group == "knowledge" and memory else 0
        remaining -= reserve
        for row in rows:
            key = row["name"], row["body"]
            if key in seen:
                continue
            seen.add(key)
            cost = int(bool(result[group]))
            if remaining < cost + 32:
                continue
            item = dict(row, body=row["body"][:remaining])
            if len(encode(item)) + cost > remaining or len(item["body"]) < len(row["body"]):
                lo, hi = 0, len(item["body"])
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    item["body"] = row["body"][:mid] + "…"
                    if len(encode(item)) + cost <= remaining:
                        lo = mid
                    else:
                        hi = mid - 1
                if not lo:
                    continue
                item["body"] = row["body"][:lo] + "…"
            result[group].append(item)
            remaining -= len(encode(item)) + cost
        remaining += reserve
    return encode(result)


def model_prefix(c, tenant, user, session, job, memory, matches, *, isolated=False, details=False):
    """Single requests use only the selected skill and the current task."""
    skill = ""
    if isolated:
        return ("", "", []) if details else ""
    if job.get("skill"):
        row = c.execute(
            "select body from docs where t=? and u=? and kind='技能' and name=? "
            "order by rowid desc limit 1", (tenant, user, job["skill"]),
        ).fetchone()
        if row is None:
            raise ValueError("selected skill no longer exists")
        skill = row[0]
    if job.get("context_mode") == "single":
        prefix = skill + "\n" if skill else ""
        return (prefix, skill, []) if details else prefix

    context = bounded_context(skill, memory, matches)
    history = c.execute(
        """select json_extract(body,'$.text'),output from jobs
           where t=? and u=? and sid=? and status='done'
           and json_extract(body,'$.kind') in ('模型','AgentScope')
           and coalesce(json_extract(body,'$.context_mode'),'conversation')!='single'
           order by created desc limit 4""",
        (tenant, user, session),
    )
    turns = []
    for row in history:
        pair = tuple(row)
        if len(encode([pair] + turns)) > 4000:
            if not turns:
                # Keep the most recent exchange even if it needs an excerpt.
                pair = tuple(value if len(value) <= 1500 else "…" + value[-1500:] for value in pair)
                while len(encode([pair])) > 4000:
                    pair = tuple(
                        "…" + value[-len(value) // 2:] if len(value) > 300 else value
                        for value in pair
                    )
                turns.append(pair)
            break
        turns.insert(0, pair)
    prefix = context + "\n" + encode(turns) + "\n"
    return (prefix, skill, turns[::-1]) if details else prefix
