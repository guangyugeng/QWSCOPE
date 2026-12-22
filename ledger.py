"""One row per matched run, with retries and failures already aggregated."""
import json,sys,html
from pathlib import Path

def ledger(rows,tenant):
    result={}
    for r in rows:
        if r['tenant']!=tenant:continue
        k=r['pair_id']
        if not k or k in result:raise ValueError('missing or duplicate pair')
        b,running=r['baseline'],r['candidate']
        def total(row):
            values=[row[x] for x in ('input','output','decision','other')]
            if not all(type(n)==int and n>=0 for n in values) or type(row['success'])!=bool:raise ValueError('usage')
            return sum(values)
        result[k]=(total(b),total(running),int(b['success']),int(running['success']))
    if not result:raise ValueError('empty')
    return result

def render(rows,tenant):
    values=ledger(rows,tenant)
    b,c,x,y=map(sum,zip(*values.values()))
    rate=f'{(b-c)/b:.2%}' if b else '—'
    body=''.join(f'<tr><td>{html.escape(k)}</td><td>{m:,}</td><td>{n:,}</td><td>{m-n:,}</td><td>{i} → {j}</td></tr>' for k,(m,n,i,j) in values.items())
    return f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Token 对账</title>
    <style>body{{margin:5%;font:16px/1.8 system-ui;color:#183544}}article{{overflow:auto}}table{{width:100%;text-align:left;white-space:nowrap}}td,th{{padding:12px;border-bottom:1px solid #eee}}h1{{color:#087866}}</style>
    <b>AgentOps　/　{html.escape(tenant)}　/　导入数据</b><h1>净节省 {b-c:,} Token　·　{rate}</h1>
    <p>基线 {b:,}　优化后 {c:,}　配对 {len(values)}　成功任务 {x} → {y}</p>
    <p>两组均包含输入、输出、决策及其他模型用量。负值表示增加。请核实是否包含失败和重试。</p>
    <article><table><tr><th>配对 ID</th><th>基线</th><th>优化后</th><th>净节省</th><th>成功状态</th></tr>{body}</table></article></html>"""

if __name__=='__main__':
    source,tenant,out=sys.argv[1:]
    Path(out).write_text(render(json.loads(Path(source).read_text(encoding='utf8')),tenant),encoding='utf8')
