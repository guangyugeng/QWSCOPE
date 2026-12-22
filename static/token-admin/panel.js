// Admin extension. Preserve the console's router, shell, menu groups and dialogs.
// Loaded only by GET /admin, after console.js and before app.js.
(() => {
const baseMenu = workspace.menu
const baseRender = workspace.render
const title = 'Token 治理'
workspace.menu = role => {
  const menu = baseMenu(role)
  if (role) menu.服务治理 = [...menu.服务治理, title]
  return menu
}
workspace.render = async name => {
  if (name === title) {
    if (!admin || !data.admin) return
    main.innerHTML = '<div id="tg"><p>正在读取用量…</p></div>'
    return panel(main.firstElementChild, data)
  }
  await baseRender(name)
  if (!admin || page!==name || !['应用观测','告警管理','计费管理','网关'].includes(name)) return
  const row=main.querySelector('.cp > .row')
  if (row) row.insertAdjacentHTML('beforeend',goBtn(title,'blue'))
  if (name==='计费管理') {
    const notice=main.querySelector('.cp .notice')
    if (notice) notice.textContent='按各模型实际调用量和当前单价折算。涉及多个模型的任务分别在各模型下计数。历史任务按原模型统计，不含外部上报。'
  }
  if (name==='告警管理') {
    const summary=await api('governance/overview?days=1&view=alerts')
    if (page!==name || !row?.isConnected) return
    const t=summary.total
    row.insertAdjacentHTML('afterend',`<div class="notice">今日 Token 告警与异常 ${fmt(t.alerts+t.tool_errors+t.tool_blocked)} 条　模型拦截 ${fmt(t.blocked)} 次　工具拦截 ${fmt(t.tool_blocked)} 次　缺用量 ${fmt(t.missing)} 条</div>`)
  }
}

const modes = {observe:'仅采集', alert:'超额预警', degrade:'缩减输出', block:'超额拦截'}
const scopes = {agent:'智能体', user:'成员', department:'部门', project:'项目'}
const groups = {...scopes, model:'模型', task:'任务'}
const states = {ok:'已结算', cached:'缓存命中', pending:'已预留', blocked:'已拦截', error:'调用失败', missing:'缺用量', expired:'预留过期'}
const actions = {history:'历史任务',allow:'放行', alert:'预警', degrade:'缩减输出', block:'拦截', cache:'缓存', report:'外部采集'}
const fields = {
  simple_output:'简单问答输出上限', focus_excerpt:'定位长文命中片段',
  personal_cache:'本人跨会话精确复用', cache_seconds:'缓存有效期（秒）',
  lifetime:'全局累计总额', task_warning:'单任务高耗阈值', auto_pause:'拦截后自动暂停成员',
  loop_guard:'循环检测',duplicate_guard:'重复请求检测',spike_guard:'单次高耗与暴涨检测',
  compress:'历史对话压缩',dynamic:'动态上下文窗口',deduplicate:'重复 Prompt 与资料去重',
  rerank:'检索结果重排序',routing:'智能模型选择',simple_window:'简单任务窗口',
  tool_guard:'启用 MCP 工具拦截',tool_repeats:'每分钟同参数调用上限',denied_tools:'禁用工具',
  daily:'租户每日', minute:'滚动 60 秒', task:'单任务累计', user:'每位成员每日',
  department:'每个部门每日', project:'每个项目每日', agent:'每个智能体每日',
  warning:'预警阈值 (%)', spike:'单次高耗阈值', repeats:'同一请求每分钟次数', rounds:'每任务最多调用次数',
  context:'单次输入预算', output:'最大输出 Token', top_k:'检索条数', retrieval:'检索字节预算',
  action:'执行方式', optimize:'高级优化', simple:'简单任务', complex:'复杂任务',
  rules:'专属配额', paused:'暂停成员', bindings:'部门与项目归属'
}
const money = n => n == null ? '—' : '¥'+n.toFixed(6)
const fmt = n => n == null ? '—' : n.toLocaleString('zh-CN')
const stamp = t => new Date((t + 28800)*1000).toISOString().slice(5,19).replace('T',' ')
const select = (name, options, value) =>
  `<select name="${name}" aria-label="${fields[name] || name}">${Object.entries(options).map(([k,v]) =>
    `<option value="${esc(k)}" ${String(value)===k?'selected':''}>${esc(v)}</option>`).join('')}</select>`
const empty = text => `<div class="tg-empty">${text}</div>`
const card = (name,value,note) => `<section><label>${name}</label><strong>${value}</strong><small>${note}</small></section>`
const row = (label,value) => `<div class="tg-row"><span>${label}</span><b>${value}</b></div>`
const grid = (heads, rows) => `<div class="tg-scroll"><table><thead><tr>${heads.split('|').map(x=>'<th>'+x+'</th>').join('')}</tr></thead><tbody>${rows.map(r=>'<tr>'+r.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')}</tbody></table></div>`

function chart(d,days,grain) {
  const series=grain==='day'?d.series:d.trends[grain]
  if (!series.some(x=>x.tokens)) return empty('暂无模型消耗，完成首次调用后即可查看趋势')
  const n = grain!=='day'?12:days===1?24:days
  const peak = Math.max(1,...series.map(x=>x.tokens))
  const buckets = new Map(series.map(x=>[x.bucket,x]))
  const bars = Array.from({length:n}, (_,i)=>{
    const data = buckets.get(i) || {tokens:0}
    const label = data.label?(grain==='month'?data.label.slice(2,7):data.label.slice(5)):days===1?String(i).padStart(2,'0')+'时':stamp(d.now-(days-1-i)*86400).slice(0,5)
    const parts = [data.input||0,data.output||0,data.tokens-(data.input||0)-(data.output||0)]
    const tip = label+' · 共 '+fmt(data.tokens)+' · 输入 '+fmt(data.input)+' · 输出 '+fmt(data.output)
    return `<div tabindex="0" aria-label="${tip}" title="${tip}" class="tg-col">
      ${parts.map((v,j)=>`<i class="tone${j}" style="height:${v/peak*100}%"></i>`).join('')}
      <small>${i%Math.ceil(n/8)===0?label:''}</small></div>`
  }).join('')
  return `<div class="tg-plot"><div><small>${fmt(peak)}</small><small>${fmt(Math.round(peak/2))}</small><small>0</small></div><div class="tg-bars">${bars}</div></div>`
}

function overview(d, days, group, grain) {
  const t = d.total, p = d.policy, b = d.today
  const pct = (b.tokens+(b.pending||0)+(b.estimated||0))*100/p.daily
  const rate = t.judged_tokens ? (1000*t.valid_passed/t.judged_tokens).toFixed(2) : '—'
  const range = days===1?'今日':'近 '+days+' 天'
  const quota = new Map(p.rules.filter(x=>x.enabled!==false&&x.scope===group).map(x=>[x.name,x.limit]))
  const rank = d.ranking.map((x,i)=>{
    const percent = t.tokens?x.tokens*100/t.tokens:0
    const limit = quota.get(x.name) || p[group]
    const name = group==='task'?`<button class="link" data-analyze="${esc(x.name)}">${esc(x.name)}</button>`:esc(x.name)
    return [i+1,name,`<div class="tg-share"><i style="width:${percent}%"></i></div>${percent.toFixed(1)}%`,
      fmt(x.tokens), fmt(x.calls), fmt(x.blocked), money(x.cost), fmt(limit)]
  })
  return `<div class="tg-cards">
    ${card(range+'消耗',fmt(t.tokens),fmt(t.calls)+' 条调用记录 · '+fmt(t.missing)+' 条缺用量')}
    ${card('输入 / 输出',fmt(t.input)+' / '+fmt(t.output),'仅统计已返回明细的调用')}
    ${card('缓存节省估算',fmt(t.saved),'按本地缓存历史用量估算')}
    ${card('异常与预警',fmt(t.alerts+(t.tool_blocked||0)+(t.tool_errors||0)),`<button class="link" data-tab="4" data-alert="1">查看记录 →</button> 模型 / 工具拦截 ${t.blocked} / ${t.tool_blocked||0}`)}
    </div>
    <div class="tg-split">
      <section><div class="tg-head"><h2>消耗趋势</h2>${select('趋势粒度',{day:days===1?'今日每小时':'按日',week:'近 12 自然周',month:'近 12 自然月'},grain)}<div class="tg-key"><i class="tone0"></i>输入 <i class="tone1"></i>输出 <i class="tone2"></i>未拆分</div></div>
        ${chart(d,days,grain)}
        <div class="tg-pages"><small>${grain==='day'?range:grain==='week'?'周一开始 · 北京时间':'按自然月 · 北京时间'}</small>
        <button class="link" data-session="">逐轮对话消耗 →</button></div></section>
      <section><div class="tg-head"><h2>今日预算</h2><small>北京时间</small></div>
        <strong class="${pct>=p.warning?'tg-red':''}">${pct.toFixed(1)}%</strong>
        <div class="tg-meter"><i style="width:${Math.min(100,pct)}%"></i><b style="left:${p.warning}%"></b></div>
        ${row('已用 / 额度',fmt(b.tokens)+' / '+fmt(p.daily))}
        ${row('调用中预留',fmt(b.pending))}
        ${b.estimated?row('缺用量预估占额',fmt(b.estimated)):''}
        ${row('预计全天用量',fmt(b.forecast))}
        <small>按今日平均速率线性推算，首小时不预测</small></section>
    </div>
    <section><div class="tg-head"><h2>消耗排行 <small>前 20 项</small></h2>${select('统计维度',groups,group)}</div>
      ${rank.length?grid('排名|'+groups[group]+'|消耗占比|Token|调用|拦截|估算费用|'+(group==='task'?'任务额度':'每日额度'), rank):empty('当前时段暂无记录')}
      <div class="tg-pages"><span>已计价部分 <b>${money(t.cost)}</b></span>
        <small>未配置单价 ${fmt(t.unpriced)} Token · 归档任务 ${fmt(t.historical)} 条</small>
        ${goBtn('计费管理','link')}</div></section>
    <div class="tg-split"><section><h2>优化效果</h2>
        ${row('缓存读取 / 写入 · 已含在输入内',fmt(t.cache_read)+' / '+fmt(t.cache_write))}
        ${row('上下文减少字节数',fmt(t.trimmed))}
        ${row('调用失败',fmt(t.errors))}
      </section><section><h2>评测效率</h2>
        ${row('通过 / 已评测',fmt(t.passed||0)+' / '+fmt(t.judged))}
        ${row('每千 Token 通过样本数',rate)}
        <small>仅按有用量的已评分调用计算</small></section></div>`
}

const issues={'':'全部来源与状态',missing:'平台 · 缺用量',failed:'平台 · 失败或超时',truncated:'平台 · 输出触顶'}
function ledger(rows, alerts, offset, task, paused, issue) {
  const list = rows.slice(0,50).map((x,i)=>[
    stamp(x.at),esc(x.user)+'<br><small>'+esc(x.department)+' / '+esc(x.project)+'</small>',
    esc(x.agent)+'<br><small>'+esc(x.model)+'</small>',
    ['missing','pending','expired'].includes(x.state)?'—':fmt(x.total)+'<br><small>'+fmt(x.input)+' / '+fmt(x.output)+'</small>',
    fmt(x.cache_read)+' / '+fmt(x.cache_write),
    `<b class="${x.reason?'tg-red':''}">${states[x.state]} · ${actions[x.decision]}</b><br><small>${esc(x.reason)||'v'+x.revision}</small>`,
    `<button class="link" data-info="${i}">明细</button><button class="link" data-analyze="${esc(x.task)}">成本</button>`+
    (x.session?`<button class="link" data-trace="${i}">调用链</button>`:'')+(x.source==='local'?`<button class="link" data-pause="${i}">${paused.includes(x.user)?'恢复':'暂停'}</button>`:'')
  ])
  return `<section><form id="tg-filter" class="tg-head"><h2>逐次调用</h2>
    ${select('异常类别',issues,issue)}
    <label><input type="checkbox" name="alerts" ${alerts?'checked':''}> 只看异常和预警</label>
    <input name="task" placeholder="按完整任务 ID 查询" maxlength="120" value="${esc(task)}"><button>查询</button></form>
    ${list.length?grid('时间|成员|智能体 / 模型|总量及输入 / 输出|缓存读 / 写|状态与原因|操作',list):empty('没有符合条件的调用')}
    <div class="tg-pages"><button data-move="-50" ${offset?'':'disabled'}>上一页</button> 第 ${offset/50+1} 页 <button data-move="50" ${rows.length>50?'':'disabled'}>下一页</button></div></section>`
}

function analysis(a,task) {
  const list=(name,items,k)=>`<section><h2>${name}排行</h2>${!items.length?empty('暂无记录'):
    grid('排名|'+name+'|消耗量|费用',items.map((x,i)=>[i+1,esc(x[k]),fmt(x.tokens),money(x.cost)]))}</section>`
  return `<section><form id="tg-analysis" class="tg-head"><h2>单任务成本与冗余分析</h2>
      <input name="task" placeholder="完整任务 ID，留空查看全部" maxlength="120" value="${esc(task)}">
      <button>分析</button>${task?'<button type="button" data-tab="1">清除筛选</button>':''}</form>
      <div class="tg-cards">
        ${card('实测 Token',fmt(a.tokens||0),'未定价 '+fmt(a.unpriced||0))}
        ${card('已计价费用',money(a.cost),'基于计费管理当前单价')}
        ${card('重复 Prompt',fmt(a.repeated)+' 次','同一成员、智能体与模型的重复指令')}
        ${card('候选上下文重复',fmt(a.redundant)+' B','完全重复的历史问题、资料和技能')}
      </div>
      ${a.tasks.length?grid('任务 ID · 查看调用|智能体 / 成员|输入 / 输出|总量|费用|Prompt 字节|候选重复字节|裁减字节',
        a.tasks.map(x=>[`<button class="link" data-task="${esc(x.task)}">${esc(x.task)}</button>`,esc(x.agent)+' / '+esc(x.user),
        fmt(x.input)+' / '+fmt(x.output),fmt(x.tokens),money(x.cost),fmt(x.prompt),fmt(x.redundant),fmt(x.trimmed)])):empty('暂无任务')}
      <p>按消耗展示前 25 项。重复指令只统计已发出请求的重复部分，不等于可节省的 Token。</p>
    </section>
    <div class="tg-pair">${list('智能体',a.agents,'agent')}${list('模型',a.models,'model')}</div>
    <section><h2>工具调用与检索</h2>
      <p>内网工具单独计量耗时和传输字节。模型用量已计入任务，工具内部模型仅按采集接口上报值计入。</p>
      ${a.tools.length?grid('类型|工具|请求|拦截|失败|请求字节|返回字节|总耗时 ms',a.tools.map(x=>[esc(x.kind),esc(x.name),
        ...['requests','blocked','errors','request_bytes','response_bytes','latency'].map(k=>fmt(x[k]))])):empty('暂无工具记录')}
      ${a.reported.length?grid('上报工具|输入|输出|Token|费用',a.reported.map(x=>[esc(x.tool),fmt(x.input),fmt(x.output),fmt(x.tokens),money(x.cost)])):''}
    </section>`
}

function turns(list,session,offset) {
  return `<section><form id="tg-turns" class="tg-head"><h2>逐轮对话消耗</h2>
      <input name="session" maxlength="120" placeholder="按会话 ID 查询" value="${esc(session)}"><button>查询</button>
      <button type="button" data-tab="0">返回监控</button></form>
      <p>按会话和轮次聚合。一次提交为一轮，合并 SOP 步骤和多模型调用，外部采集使用上报轮次。</p>
      ${list.length?grid('时间 / 成员|会话 · 点击筛选|轮次 / 任务|模型|输入 / 输出|缓存读 / 写|Token|费用',
        list.slice(0,50).map(x=>[stamp(x.at)+'<br>'+esc(x.user),x.sid?`<button class="link" data-session="${esc(x.sid)}">${esc(x.sid)}</button>`:'—',
          x.task?`<button class="link" data-analyze="${esc(x.task)}">${esc(x.turn)}</button>`:esc(x.turn)+' · '+x.tasks+' 项',
          esc(x.models),fmt(x.input)+' / '+fmt(x.output),fmt(x.cache_read)+' / '+fmt(x.cache_write),fmt(x.tokens),
          money(x.cost)+(x.unpriced?'<br>未定价 '+fmt(x.unpriced):'')])):empty('没有符合条件的记录')}
      <div class="tg-pages"><button data-move="-50" ${offset?'':'disabled'}>上一页</button>第 ${offset/50+1} 页
        <button data-move="50" ${list.length>50?'':'disabled'}>下一页</button></div></section>`
}

function incidents(a,p) {
  const suspended=p.paused.map((x,i)=>`<button data-resume="${i}">${esc(x)} · 解除暂停</button>`).join('')
  return `<section><div class="tg-head"><h2>暂停与恢复</h2><button data-tab="5">配置异常规则</button></div>
    <div class="tg-tags">${suspended||'<small>暂无暂停成员</small>'}</div>
    ${a.tool_events.length?'<h3>最近工具异常</h3>'+grid('时间|成员|工具|原因|任务|版本',a.tool_events.map(x=>[
      stamp(x.at),esc(x.user),esc(x.name),esc(x.reason)||'执行失败',esc(x.task),'v'+x.revision])):''}
    </section>`
}

function policyForm(p, account, tab, d, a) {
  const models={'':'沿用现有路由',...Object.fromEntries(account.models.map(x=>[x,x]))}
  const numbers=names=>names.split(' ').map(k=>{
    const [min,max]=({lifetime:[0,1e12],task_warning:[0,1e12],warning:[1,100],repeats:[1,100],rounds:[1,500],
      simple_output:[0,2048],cache_seconds:[0,3600],context:[256,64000],simple_window:[256,64000],tool_repeats:[1,100],output:[1,2048],top_k:[0,20],retrieval:[0,16000]})[k]||[1,1e12]
    return `<label>${fields[k]}<input required type="number" min="${min}" max="${max}" name="${k}" value="${p[k]}"></label>`
  }).join('')
  const switches=names=>`<div class="tg-switches">${names.split(' ').map(k=>
    `<label><input type="checkbox" name="${k}" ${p[k]?'checked':''}> ${fields[k]}</label>`).join('')}</div>`
  const chips=(values,kind)=>values.map((x,i)=>`<button type="button" data-remove="${kind}" data-idx="${i}">${esc(x)}　×</button>`).join('')
  const mode=()=>`<div class="tg-head"><h2>租户执行方式 · v${p.revision}</h2>${select('action',modes,p.action)}</div>
    <p>仅采集时不执行模型配额。预警模式放行超额。缩减模式先降低输出上限，无法容纳输入时拦截。手动暂停和独立启用的工具限制始终生效。</p>`
  let content
  if(tab===2) {
    const b=d.today
    content=`<div class="tg-cards">
      ${card('累计占额',fmt(b.lifetime),p.lifetime?'全局总额 '+fmt(p.lifetime):'未限制累计额度')}
      ${card('今日实测',fmt(b.tokens),'每日 '+fmt(p.daily))}
      ${card('滚动分钟占额',fmt(b.minute),'每分钟 '+fmt(p.minute))}
      ${card('专属规则',p.rules.filter(x=>x.enabled!==false).length+' 条生效','归属 '+Object.keys(p.bindings).length+' 人')}</div>
      <section>${mode()}<div class="tg-fields">${numbers('lifetime daily minute warning task context output rounds user department project agent')}</div>
      <p>全局累计额度覆盖当前租户已入账的全部历史，0 表示不限。每日按北京时间零点重置。单次输入以 UTF-8 字节加消息开销预留。</p></section>
      <section><h2>专属配额</h2><p>同名规则覆盖该维度默认日额度。停用后恢复默认额度，保留配置。智能体可额外设置单任务调用上限，与全局次数限制取较小值。</p>
      ${p.rules.length?grid('维度|名称|日额度|单任务调用上限|状态|管理',p.rules.map((r,i)=>[scopes[r.scope],esc(r.name),fmt(r.limit),fmt(r.calls_per_task),r.enabled===false?'已停用':'生效中',
        `<button type="button" data-toggle="${i}">${r.enabled===false?'启用':'停用'}</button> <button type="button" data-remove="rules" data-idx="${i}">删除</button>`])):''}
      <div class="tg-head">${select('范围',scopes,'user')}<input name="target" maxlength="120" placeholder="名称"><input type="number" name="limit" min="1" max="1000000000000" placeholder="每日额度"><input type="number" name="agent_calls" min="1" max="500" placeholder="仅智能体 · 每任务调用上限"><button type="button" data-add="rules">添加或更新</button></div>
      <h3>成员归属</h3><div class="tg-tags">${chips(Object.entries(p.bindings).map(([u,b])=>u+' · '+b.department+' / '+b.project),'bindings')}</div>
      <div class="tg-head">${select('成员',Object.fromEntries(account.members.map(x=>[x.u,x.u])),account.u)}
      <input name="dept" maxlength="120" placeholder="部门"><input name="proj" maxlength="120" placeholder="项目"><button type="button" data-add="bindings">设置归属</button></div></section>`
  } else if(tab===3) {
    const hitRate = a.eligible ? (100*a.tracked_hits/a.eligible).toFixed(1)+'%' : '—'
    const drill = (key,n) => `<button type="button" class="link" data-tab="4" data-issue="${key}">${issues[key].split(' · ')[1]} ${fmt(n)} →</button>`
    content=`<div class="tg-cards">
      ${card('本地缓存命中',fmt(a.hits)+' 次','命中率 '+hitRate+' · 个人复用 '+fmt(a.personal_hit)+' 次')}
      ${card('缓存避免用量',fmt(a.avoided),'按首次报告的 Token 估算')}
      ${card('上下文净裁减',fmt(a.trimmed-a.growth)+' B','已扣除新增字节，负数表示变长')}
      ${card('输出触顶',fmt(a.truncated)+' 次','网关返回长度限制 · 简单问答限额 '+fmt(a.short_cap)+' 次')}</div>
      <section><div class="tg-head"><h2>内网推理用量</h2><small>仅平台调用 · 不含外部上报及升级前历史</small></div>
      ${row('平台调用 / 平均耗时',fmt(a.calls)+' 次 / '+fmt(a.mean_ms)+' ms')}
      ${row('已标记启用缓存 / 其中命中',fmt(a.eligible)+' / '+fmt(a.tracked_hits))}
      ${row('已报告 Token / 缺用量预留',fmt(a.tokens)+' / '+fmt(a.held))}
      <div class="tg-issues">${drill('missing',a.missing)}${drill('failed',a.failures)}${drill('truncated',a.truncated)}</div>
      <small>调用次数与平均耗时不含缓存命中和预留过期。命中率只统计已标记启用缓存的请求。缺用量预留仅计配额，触顶可能与缺用量重叠。</small>
      ${row('已结算 / 缺用量 / 失败或超时', [a.measured,a.missing,a.failures].map(fmt).join(' / '))}
      ${row('高级优化请求 / 长文片段定位',fmt(a.optimized)+' / '+fmt(a.shifted))}
      ${row('跳过检索的模型请求',fmt(a.retrieval_skipped)+' 次')}
      ${row('去重条数 / 压缩历史轮数',fmt(a.dedup)+' / '+fmt(a.compressed))}
      <p>上限只约束生成长度。观察输出触顶和任务质量，再调整额度。字节变化与输出限额不折算为已节省 Token。</p></section>
      <section><h2>精确缓存</h2>${switches('personal_cache')}
      <div class="tg-fields">${numbers('cache_seconds')}</div>
      <p>独立于高级优化。需用户勾选精确缓存，0 秒停用所有新读写。个人复用仅适用于同租户同成员的普通简单问答，要求当前指令、最终提示词、模型及策略完全一致。仅复用网关明确返回 stop 且用量有效的回答。更新策略会使旧缓存失效。</p></section>
      <section><h2>模型分级路由</h2>${switches('optimize routing')}
      <p>总开关控制模型选择和上下文优化。仅使用现有路由允许的内网模型，不对当前指令做摘要。</p>
      <div class="tg-fields"><label>简单任务模型${select('simple',models,p.simple)}</label><label>复杂任务模型${select('complex',models,p.complex)}</label>
        ${numbers('simple_window context simple_output output')}</div>
      <p>开启高级优化后，简单问答可使用更低的输出上限。0 表示沿用最大值。复杂、代码、规划、评审、技能、记忆写入及多步任务不使用简单问答上限。</p></section>
      <section><h2>上下文与检索</h2>${switches('compress dynamic deduplicate rerank focus_excerpt')}
      <div class="tg-fields">${numbers('top_k retrieval')}</div>
      <p>优先保留近期对话。复杂任务使用完整窗口。检索按短语、标题与词项命中重排。条数或检索字节预算设为 0 可跳过模型任务的检索，独立检索仍可用。开启片段定位后，超长资料可截取命中词附近的原文。</p>
      ${row('优化后注入的历史 / 检索字节',fmt(a.history_bytes||0)+' / '+fmt(a.reference_bytes||0))}</section>
      <section><h2>低价值工具拦截</h2>${switches('tool_guard')}
        <p>独立开关。按成员、MCP 工具名与相同参数限制滚动分钟内的重复执行。禁用名单中的工具直接拒绝。</p>
        <div class="tg-fields">${numbers('tool_repeats')}</div>
        <label>禁用工具名，每行一个<textarea name="denied_tools" rows="3" placeholder="填写 MCP 工具名">${esc(p.denied_tools.join('\n'))}</textarea></label>
        <small>已配置工具　${esc((account.tools||[]).join('、'))||'暂无'}</small></section>`
  } else {
    content=`<section>${mode()}${switches('loop_guard duplicate_guard spike_guard auto_pause')}
        <div class="tg-fields">${numbers('rounds repeats spike task_warning')}</div>
        <p>单任务高耗阈值为 0 时关闭。循环检测识别任务内重复的 1 至 4 步序列。自动暂停仅在模型超额、循环或轮次被拦截时触发，持续到管理员解除。</p>
        <div class="tg-tags">${[2,3,4].map((i,j)=>`<button type="button" data-tab="${i}">${['预算分配','模型路由与压缩','暂停与解除'][j]} →</button>`).join('')}</div></section>`
  }
  return `<form id="tg-policy">${content}
    <div class="tg-save"><button type="button" data-simulate>试算已生效策略</button><small data-version>v${p.revision} · 保存后对本租户新调用生效</small>
    <button type="button" data-reset>放弃更改</button><button class="blue">保存策略</button></div></form>`
}

function panel(root, account) {
  let days=7, group='agent', tab=0, offset=0, alerts=false, task='', seq=0, d, rows, draft, dirty=false
  let grain='day', turnView=false, session='', stats, loading=false
  let issue='', saving=false
  const tabs = ['消耗监控','消耗分析','配额治理','优化引擎','异常治理','策略中心']
  async function refresh() {
    const id = ++seq
    loading=true
    const previous=root.querySelector('#tg-body')
    if (previous) previous.inert=true
    try {
      const view = turnView?'status':['monitor',null,'quota',null,'incidents','audit'][tab]
      const path = tab===3?'economy?days='+days:tab===1?
        'analysis?'+new URLSearchParams({days,task,panel:true}):
        'overview?'+new URLSearchParams({days,group,view,task})
      const [snapshot,list,trends] = await Promise.all([
        api('governance/'+path),
        tab===4?api('governance/events?'+new URLSearchParams({days,alerts,task,offset,issue})):
          turnView?api('governance/turns?'+new URLSearchParams({days,session,offset})):[],
        tab===0 && !turnView && grain!=='day'?api('governance/trends'):null
      ])
      if (id!==seq || !root.isConnected || dirty) return
      d={...snapshot,trends}
      stats=tab===3?snapshot.stats:snapshot
      rows=list
      draft=structuredClone(d.policy)
      root.innerHTML = `<div class="tg-head"><h1>Token 治理</h1><span class="tg-mode">${modes[d.policy.action]}</span>
        <span class="grow"></span><small>${tab===0&&!turnView?'每 30 秒刷新 · ':''}更新于 ${stamp(d.now).slice(6)}</small>
        ${[0,1,3,4].includes(tab)?select('时段',{1:'今日',7:'近 7 天',14:'近 14 天',30:'近 30 天'},days):''}
        <button data-reset>刷新</button></div>
        <div class="tg-tabs">${tabs.map((name,i)=>`<button data-tab="${i}" class="${i===tab?'chosen':''}">${name}</button>`).join('')}</div>
        <div id="tg-body"></div>`
      body()
      const strip=root.querySelector('.tg-tabs')
      const chosen=strip?.querySelector('.chosen')
      if (chosen) strip.scrollLeft=chosen.offsetLeft-(strip.clientWidth-chosen.offsetWidth)/2
    } catch(e) {
      if (id===seq && root.isConnected) {
        root.innerHTML='<p class="error">'+esc(e.message)+'</p><button data-reset>重试</button>'
      }
    } finally {
      if (id===seq) {
        loading=false
        if (previous) previous.inert=false
      }
    }
  }
  function body() {
    root.querySelector('#tg-body').innerHTML = [
      ()=>turnView?turns(rows,session,offset):overview(d,days,group,grain),
      ()=>analysis(stats,task),
      ()=>policyForm(draft,account,tab,d,stats),
      ()=>policyForm(draft,account,tab,d,stats),
      ()=>(issue?'':incidents(stats,d.policy))+ledger(rows,alerts,offset,task,d.policy.paused,issue),
      ()=>policyForm(draft,account,tab,d,stats)+'<section><h2>策略审计 · 最近 50 次策略变更</h2>'+(d.audit.length?grid('版本|时间|管理员|变更后的值',d.audit.map(x=>[
        'v'+x.revision, stamp(x.at), esc(x.actor),
        Object.entries(x.changes).map(([k,v])=>esc(fields[k]||k)+' · '+esc(k==='action'?modes[v]:JSON.stringify(v))).join('<br>')||'无变化'
      ])):empty('尚未修改默认策略'))+'</section>'
    ][tab]()
  }
  const read = f => {
    for (const k in draft) {
      const el=f.elements.namedItem(k)
      if (el && k==='denied_tools') draft[k]=[...new Set(el.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean))]
      else if (el) draft[k]=el.type==='checkbox'?el.checked:el.type==='number'?Number(el.value):el.value
    }
  }
  function markDirty() {
    dirty=true
    const label=root.querySelector('[data-version]')
    if (label) label.textContent='v'+draft.revision+' · 有未保存的修改'
  }
  async function save() {
    if (saving || loading) return
    ++seq
    saving=root.inert=true
    try {
      const saved=await api('governance/policy',draft)
      if (!root.isConnected) return
      dirty=false
      notify('治理策略已保存 · v'+saved.revision)
      await refresh()
    } catch(e) {
      if (root.isConnected) {
        const label=root.querySelector('[data-version]')
        if (label) label.textContent='未保存 · '+e.message
        notify(e.message)
      }
    } finally { saving=root.inert=false }
  }
  root.oninput = e => {
    if (e.target.closest('#tg-policy')) markDirty()
  }
  root.onchange = e => {
    if (saving) return
    if (e.target.name==='异常类别') e.target.form.requestSubmit()
    if (e.target.name==='时段') {
      if (dirty&&!confirm('放弃尚未保存的修改？')) { e.target.value=String(days); return }
      dirty=false;days=+e.target.value;offset=0;grain='day';refresh()
    }
    if (e.target.name==='趋势粒度') {grain=e.target.value;refresh()}
    if (e.target.name==='统计维度') { group=e.target.value; refresh() }
    if (e.target.name==='alerts') e.target.form.requestSubmit()
  }
  root.onsubmit = e => {
    e.preventDefault()
    const f=e.target
    if (f.id==='tg-analysis') {
      task=f.elements.task.value.trim();refresh()
    } else if (f.id==='tg-turns') {
      session=f.elements.session.value.trim();offset=0;refresh()
    } else if (f.id==='tg-filter') {
      task=f.elements.task.value.trim()
      alerts=f.elements.alerts.checked
      issue=f.elements['异常类别'].value
      offset=0
      refresh()
    } else {
      if (['target','limit','dept','proj','agent_calls'].some(k=>f.elements[k]?.value)) return notify('请先添加配额或设置归属，再保存策略')
      read(f)
      save()
    }
  }
  root.onclick = e => {
    const b=e.target.closest('button')
    if (!b || saving) return
    const a=b.dataset
    if ('tab' in a || 'reset' in a || 'task' in a || 'analyze' in a || 'session' in a) {
      if (dirty && !confirm('放弃尚未保存的修改？')) return
      dirty=false
      if (!('reset' in a)) {
        turnView='session' in a
        session=a.session||''
        tab=turnView?0:'task' in a?4:'analyze' in a?1:+a.tab
        offset=0
        task=a.task||a.analyze||''
        alerts=!!a.alert
        issue=a.issue||''
      }
      refresh()
    } else if ('simulate' in a) {
      simulate(account)
    } else if (a.move) {
      offset+=+a.move
      refresh()
    } else if (a.trace!=null) {
      const x=rows[+a.trace]
      if (x.session && /^[0-9a-f]{32}$/.test(x.task)) detail(x.task)
    } else if (a.info!=null) {
      const x=rows[+a.info]
      popup('<h2>调用明细</h2>'+grid('字段|值',Object.entries({
        任务ID:x.task,会话ID:x.session,来源:({local:'平台调用',external:'外部采集',history:'升级前任务'})[x.source],策略版本:x.revision,
        估算费用:money(x.cost),
        '耗时 (ms)':x.latency,输入:x.input,输出:x.output,缓存读:x.cache_read,缓存写:x.cache_write,
        预留:x.reserved,节省估算:x.saved,减少字节:x.trimmed,评测:x.passed==null?'—':x.passed?'通过':'未通过',
        原因:x.reason||'—'
      }).map(([k,v])=>[k,esc(v??'—')])))
    } else if (a.resume!=null) {
      const user=d.policy.paused[+a.resume]
      if (confirm('解除成员「'+user+'」的暂停限制？')) {
        draft.paused=draft.paused.filter(x=>x!==user)
        save()
      }
    } else if (a.pause!=null) {
      const u=rows[+a.pause].user
      const paused=d.policy.paused
      if (!confirm('确认'+b.textContent+'成员「'+u+'」的新模型调用？')) return
      draft.paused=paused.includes(u)?paused.filter(n=>n!==u):[...paused,u]
      save()
    } else if (a.add || a.remove || a.toggle!=null) {
      const f=b.form, els=f.elements
      if (!f.reportValidity()) return
      if (a.add!=='rules' && (els.target.value || els.limit.value || els.agent_calls?.value)) return notify('请先添加专属配额')
      if (a.add!=='bindings' && (els.dept.value || els.proj.value)) return notify('请先设置归属')
      read(f)
      if (a.toggle!=null) {
        const rule=draft.rules[+a.toggle]
        rule.enabled=rule.enabled===false
      } else if (a.remove) {
        if (a.remove==='bindings') delete draft.bindings[Object.keys(draft.bindings)[+a.idx]]
        else draft[a.remove].splice(+a.idx,1)
      } else if (a.add==='rules') {
        const name=els.target.value.trim(), scope=els['范围'].value, limit=Number(els.limit.value)
        if (!name || !limit) return notify('请填写名称与每日额度')
        const calls_per_task=Number(els.agent_calls?.value)||null
        if (scope!=='agent' && calls_per_task) return notify('只有智能体可设置单任务调用上限')
        draft.rules=draft.rules.filter(x=>x.scope!==scope || x.name!==name)
        draft.rules.push({scope,name,limit,calls_per_task,enabled:true})
      } else {
        const department=els.dept.value.trim(), project=els.proj.value.trim()
        if (!department || !project) return notify('请填写部门与项目')
        draft.bindings={...draft.bindings,[els['成员'].value]:{department,project}}
      }
      body()
      markDirty()
      notify('已修改，请保存策略')
    }
  }
  const timer=setInterval(()=>{
    if (!root.isConnected) clearInterval(timer)
    else if (!loading && tab===0 && !turnView && !document.hidden && !root.querySelector("select:focus")) refresh()
  },30000)
  return refresh()
}

function simulate(account) {
  popup(`<h2>调用前预算试算</h2><p>按已保存策略计算，不发起推理，不占额度。重复检测只在实际调用时执行。</p>
    <form id="tg-trial">
      <label>成员${select('user',Object.fromEntries(account.members.map(x=>[x.u,x.u])),account.u)}</label>
      <label>智能体名称<input required name="agent" value="模型" maxlength="120"></label>
      <label>模型别名<input required name="model" value="${esc(account.models[0]||'未指定')}" maxlength="120"></label>
      <label>任务 ID<input required name="task" value="trial" maxlength="120"></label>
      <label>预计输入含消息开销<input required type="number" min="1" name="input_budget" value="1200"></label>
      <label><input type="checkbox" name="simple_chat"> 按普通简单问答试算</label>
      <label>申请输出<input required type="number" min="1" max="2048" name="output_budget" value="1024"></label>
      <button class="blue">试算</button><p role="status"></p>
    </form>`)
  modal.querySelector('#tg-trial').onsubmit=async e=>{
    e.preventDefault()
    const result=e.target.querySelector('[role=status]')
    const body=Object.fromEntries(new FormData(e.target))
    body.input_budget=Number(body.input_budget)
    body.output_budget=Number(body.output_budget)
    body.simple_chat=body.simple_chat==="on"
    try {
      const r=await api('governance/evaluate',body)
      result.textContent=`v${r.revision} · ${actions[r.decision]} · 可用输出 ${fmt(r.output_budget)} Token　${r.reason}`
    } catch(err) { result.textContent=err.message }
  }
}
})()
