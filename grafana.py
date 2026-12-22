import json
from pathlib import Path

ds = {"type": "prometheus", "uid": "${DS_PROMETHEUS}"}
panels = []
for i, (name, query, unit) in enumerate(
    [
        (
            "各环节调用速率",
            "sum by(layer)(rate(agentops_calls_total[$__rate_interval]))",
            "ops",
        ),
        (
            "各环节错误速率",
            'sum by(layer)(rate(agentops_calls_total{status="error"}[$__rate_interval]))',
            "ops",
        ),
        (
            "平均耗时",
            "sum by(layer)(rate(agentops_duration_ms_total[$__rate_interval])) / sum by(layer)(rate(agentops_calls_total[$__rate_interval]))",
            "ms",
        ),
        (
            "窗口内失败次数",
            'sum by(layer)(increase(agentops_calls_total{status="error"}[$__range]))',
            "short",
        ),
        ("模型 Token 用量", "increase(agentops_tokens_used_total[$__range])", "short"),
        (
            "精确缓存节省 Token",
            "increase(agentops_tokens_saved_total[$__range])",
            "short",
        ),
    ]
):
    panels.append(
        dict(
            id=i + 1,
            title=name,
            type="timeseries",
            datasource=ds,
            gridPos=dict(x=i % 2 * 12, y=i // 2 * 9, w=12, h=9),
            fieldConfig=dict(defaults=dict(unit=unit), overrides=[]),
            targets=[
                dict(refId="A", expr=query, legendFormat="{{layer}}", datasource=ds)
            ],
        )
    )
dashboard = dict(
    title="AgentOps | 运行监控",
    uid="agentops-v3",
    schemaVersion=39,
    version=1,
    time={"from": "now-1h", "to": "now"},
    refresh="30s",
    panels=panels,
    __inputs=[
        dict(
            name="DS_PROMETHEUS",
            label="Tenant Prometheus",
            type="datasource",
            pluginId="prometheus",
            pluginName="Prometheus",
        )
    ],
)
if __name__ == "__main__":
    Path("Grafana-AgentOps.json").write_text(
        json.dumps(dashboard, ensure_ascii=False, indent=2), encoding="utf8"
    )
