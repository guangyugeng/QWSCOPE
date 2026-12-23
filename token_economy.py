"""Local inference controls. No network calls, model dependencies or prompt logging."""
from contextlib import contextmanager
from threading import Lock
import re


def ceiling(policy, simple=False):
    maximum = policy.output if policy.optimize or policy.action != "observe" else 2048
    if simple and policy.optimize and policy.simple_output:
        return min(maximum, policy.simple_output)
    return maximum


def excerpt(text, query, budget):
    """Move a short UTF-8 window to the strongest literal match, falling back to the prefix."""
    data = text.encode()
    if budget <= 0:
        return "", False
    if len(data) <= budget:
        return text, False
    # Require a literal phrase, identifier or adjacent CJK pair. Bound search effort.
    query = query.strip()
    terms = re.findall(r"[A-Za-z0-9_-]{2,}|[\u4e00-\u9fff]{2,}", query[:512])[:16]
    anchors = [query] if 2 <= len(query) <= 512 else []
    anchors += sorted(set(terms), key=lambda s: (-len(s), s))
    anchors += [x for s in terms if re.fullmatch(r"[\u4e00-\u9fff]+", s)
                for x in (s[i:i+2] for i in range(min(8,len(s)-1)))]
    for term in anchors[:32]:
        key = term.encode()
        if len(key) + 8 > budget:
            continue
        pos = data.find(key)
        if pos < 0:
            continue
        if pos + len(key) <= budget:
            break
        # Preserve nearby conditions and units. Never split a UTF-8 codepoint.
        start = max(0, min(pos - (budget - len(key) - 3)//3, len(data) - budget + 3))
        return "…" + data[start:start+budget-3].decode("utf8","ignore"), True
    return data[:budget].decode("utf8","ignore"), False


# Only identical, explicitly cacheable requests from one principal may wait on
# each other. Recheck SQLite after acquiring the lock. No DB lock during inference.
_guard = Lock()
_active = {}


@contextmanager
def serialize(key):
    if key is None:
        yield
        return
    with _guard:
        lock, count = _active.get(key, (None, 0))
        if lock is None:
            lock = Lock()
        _active[key] = lock, count + 1
    try:
        with lock:
            yield
    finally:
        with _guard:
            count = _active[key][1]
            if count == 1:
                del _active[key]
            else:
                _active[key] = lock, count - 1


def summary(c, tenant, start):
    """One range scan. Ignore external reports, imported history and rejected calls."""
    fields = ("optimized", "compressed", "retained", "dedup", "selected",
              "reference_bytes", "history_bytes", "shifted", "short_cap",
              "retrieval_skipped", "eligible", "personal_hit", "truncated", "growth")
    sums = ", ".join(f"coalesce(sum(json_extract(d.metrics,'$.{k}')),0) AS [{k}]" for k in fields)
    row = c.execute(f"""SELECT {sums},
          count(*) FILTER(WHERE g.state='cached') hits,
          count(*) FILTER(WHERE g.state='cached' AND json_extract(d.metrics,'$.eligible')=1) tracked_hits,
          count(*) FILTER(WHERE g.state IN ('ok','missing','error')) calls,
          round(avg(g.latency) FILTER(WHERE g.state IN ('ok','missing','error')),1) mean_ms,
          coalesce(sum(g.reserved) FILTER(WHERE g.state='missing'),0) held,
          count(*) FILTER(WHERE g.state='ok') measured,
          count(*) FILTER(WHERE g.state='missing') missing,
          count(*) FILTER(WHERE g.state IN ('error','expired')) failures,
          coalesce(sum(g.saved),0) avoided,
          coalesce(sum(g.total),0) tokens,
          coalesce(sum(g.trimmed),0) trimmed
        FROM tg_calls g LEFT JOIN tg_details d ON d.tenant=g.tenant AND d.event=g.event
        WHERE g.tenant=? AND g.at>=? AND g.source='local'
          AND g.state IN ('ok','missing','error','cached','expired')""", (tenant,start)).fetchone()
    return dict(row)
