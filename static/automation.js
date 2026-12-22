// Admin automation uses tenant-scoped versions, separate from private SOP documents.
const automation = (() => {
  const title = "SOP 与夜间调度";
  const tabs = ["SOP 管理", "夜间计划", "执行记录", "调度策略"];
  const states = {draft:"草稿", published:"已发布", disabled:"已停用"};
  const hour = n => String(n).padStart(2, "0") + ":00";
  const action = (label, call, cls="link") => btn(label, "automation." + call, cls);
  const badge = (text, cls="") => '<span class="auto-tag '+cls+'">'+esc(text)+'</span>';
  const version = v => esc(v.name) + " <small>v" + v.rev + "</small>";
  const ref = v => ({id:v.id, rev:v.rev});
  let state, tab = 0, busy = false;

  async function render(next = 0) {
    const owner = data;
    const fresh = await api("automation/state");
    if (page !== title || data !== owner || !admin || !sessionStorage.token) return;
    state = fresh;
    show(next);
  }

  function show(next) {
    tab = next;
    const {policy:p, load, day, versions, plans} = state;
    const open = day && load != null && load < p.load;
    const status = !day ? "窗口外" : load == null ? "负载未知" : open ? "允许入队" : "负载过高";
    const summary = [
      ["每日窗口 · 北京时间", hour(p.start) + " – " + hour(p.end) + (p.end<p.start?" 次日":"")],
      ["主机负载 / 上限", (load == null ? "未知" : load.toFixed(1)+"%") + " / " + p.load+"%"],
      ["已发布版本",versions.filter(v=>v.state==="published").length],
      ["启用计划 / 全部",plans.filter(r=>r.enabled).length + " / " + plans.length],
    ];
    main.innerHTML = `<section class="automation">
      <div class="row auto-head"><h1 class=grow>${title}</h1>
        ${action("刷新","render("+tab+")","")}${action("＋ 新建 SOP","edit()","blue")}</div>
      <div class="row">${badge(status,open?"ok":"")}<small>${esc(state.clock)} 北京时间　·　租户 ${esc(data.t)}　·　最多并发 ${p.limit} 个任务</small></div>
      <div class="auto-summary">${summary.map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join("")}</div>
      <div class="auto-tabs">${tabs.map((name,i)=>action(name,"show("+i+")",tab===i?"selected":"")).join("")}</div>
      ${[library, schedules, history, policy][tab]()}</section>`;
  }

  function library() {
    const seen = new Set();
    const rows = state.versions.map((v,i) => {
      const latest = !seen.has(v.id);
      seen.add(v.id);
      const isLive = v.state === "published";
      const controls = action("查看", "view("+i+")") +
        (latest ? action("编辑","edit("+i+")") : "") +
        (isLive ? action("运行","launch("+i+",false)") + action("排夜间","launch("+i+",true)") +
          action("停用","change('disable',"+i+")","link danger") :
          action("发布","change('publish',"+i+")"));
      return [version(v), badge(states[v.state],isLive?"ok":v.state==="draft"?"draft":""),
        v.body.split("\n").length, esc(v.author), date(v.stamp), controls];
    });
    return '<p>每行一步，顺序调用内网模型。编辑会生成新草稿，已发布版本和原计划保持不变。</p>' +
      (!data.models.length ? '<p class="auto-warning">当前租户未配置内网模型。可先编排 SOP，运行前请接入模型网关。</p>' : "") +
      (rows.length ? table("名称与版本 状态 步骤 创建人 保存时间 操作", rows) :
        '<div class="auto-empty"><h2>尚未创建租户 SOP</h2><p>可以从个人 SOP 导入步骤，也可以直接编写。</p>'+
        action("新建第一份 SOP","edit()","primary")+'</div>');
  }

  function schedules() {
    return '<div class=row><p class=grow>每个窗口自动入队一次。暂停或取消只影响后续入队，手动运行不占用自动次数。</p>'+
      action("＋ 新建计划","launch(null,true)","")+'</div>'+
      table("计划与编号 所属成员 状态 最近入队日 操作",state.plans.map((r,i)=>{
        const controls = (r.enabled && r.u===data.u ? action("立即运行","plan('trigger',"+i+")") : "") +
          (r.enabled ? action("暂停","plan('pause',"+i+")") :
            r.state==="disabled" ? "<small>版本已停用</small>" : action("恢复","plan('resume',"+i+")")) +
          action("取消计划","plan('cancel',"+i+")","link danger");
        const session = data.sessions.find(s=>s.id===r.sid);
        const sessionName = session ? esc(session.name) : esc(r.sid.slice(0,8));
        return [(r.sop ? version(r) : esc(r.kind || "无效计划"))+"<br><small>"+esc(r.id.slice(0,8))+"</small>",
          esc(r.u)+"<br><small>会话 · "+sessionName+"</small>",r.enabled ? (r.problem ? badge(r.problem,"warn") : badge("已启用","ok")) : badge("已暂停"),
          esc(r.last || "—"), controls];
      }));
  }

  function history() {
    return '<p>显示最近 100 条入队记录，可查看模型输出、耗时和调用链。</p>'+
      table("任务 触发方式 执行成员 入队时间 状态 详情", state.runs.map((x,i)=>[
        (x.sop ? version(x) : esc(x.kind))+(x.timer?"<br><small>计划 "+esc(x.timer.slice(0,8))+"</small>":""),
        x.day ? "自动 · "+esc(x.day) : "手动",esc(x.u),date(x.created),
        badge(labels[x.status],x.status==="done"?"ok":x.status==="error"?"warn":""),
        action("查看详情","details("+i+")"),
      ]));
  }

  function policy() {
    const p = state.policy;
    const fields = [["start","开始时间（时）",0,23],["end","结束时间（时）",0,23],
      ["load","负载上限（%）",1,100],["limit","租户并发上限",1,30]];
    return `<div class="box"><h2>租户策略 v${state.rev}</h2>
      <p>按北京时间整点计算，包含开始时间，不含结束时间。跨午夜按开始日记账。</p>
      <form onsubmit="event.preventDefault();automation.savePolicy()">
      <div class="auto-fields">${fields.map(([key,label,min,max])=>
        `<label>${label}<input type="number" required id="auto-${key}" min="${min}" max="${max}" value="${p[key]}"></label>`).join("")}</div>
      <p>负载取主机 1 分钟平均负载除以逻辑 CPU 数。达到上限或读数缺失时暂停自动入队。并发上限适用于租户全部任务。</p>
      <button class=blue>保存策略</button></form></div>`;
  }

  function view(i) {
    const v = state.versions[i];
    popup('<h2>'+version(v)+'</h2><ol class="auto-steps">'+
      v.body.split("\n").map(step=>"<li>"+esc(step)+"</li>").join("")+"</ol>");
  }

  const docs = () => data.docs.filter(d=>d.kind==="SOP");
  function edit(i) {
    const v = state.versions[i];
    const imports = !v && docs().length ? '<label>从个人 SOP 复制<select onchange="automation.copy(this.value)"><option value="">选择已有文档</option>'+
      docs().map((d,n)=>'<option value="'+n+'">'+esc(d.name)+'</option>').join("")+'</select></label>' : "";
    popup(`<h2>${v?"编辑 SOP · 新建 v"+(v.rev+1):"新建 SOP"}</h2>${imports}
      <form onsubmit="event.preventDefault();automation.save(${i ?? "undefined"})">
      <label>名称<input id=autoName required maxlength=80 value="${esc(v?.name)}" placeholder="例如　夜间工单复盘"></label>
      <label>执行步骤<textarea id=autoBody required maxlength=12000 rows=8 placeholder="归纳今天的待办事项&#10;按紧急程度排序，列出处理建议">${esc(v?.body)}</textarea></label>
      <p>每行一步，共 1 至 10 步。后续步骤会接收前面的输出。保存后本租户管理员可见。</p>
      <p class=error id=autoError role=alert></p><button class=blue>保存草稿</button></form>`);
  }

  function copy(i) {
    const d = docs()[i];
    if (d) {
      $("#autoName").value = d.name;
      $("#autoBody").value = d.body;
    }
  }

  function launch(i, nightly) {
    const choices = state.versions.map((v,n)=>v.state==="published" ?
      `<option value="${n}" ${i===n?"selected":""}>${esc(v.name)} · v${v.rev}</option>` : "").join("");
    if (!choices) return notify("请先发布一个 SOP 版本");
    popup(`<h2>${nightly?"新建夜间计划":"立即运行 SOP"}</h2>
      <label>已发布版本<select id=autoVersion>${choices}</select></label>
      <label>执行会话<select id=autoSession>${data.sessions.map(x=>
        `<option value="${esc(x.id)}" ${sid===x.id?"selected":""}>${esc(x.name)} · v${x.rev}</option>`).join("")}</select></label>
      <p>将使用当前管理员的会话、记忆和知识库。${nightly?"计划固定使用所选版本，当前窗口内可能立即入队。":"本次运行不受夜间窗口限制。"}</p>
      <p class=error id=autoError role=alert></p>${action(nightly?"创建计划":"确认运行","submit("+nightly+")","blue")}`);
  }

  async function send(op, body, next, msg) {
    if (busy) return;
    busy = true;
    const owner = data;
    try {
      await api("automation/"+op, body);
      if (page !== title || data !== owner || !sessionStorage.token) return;
      modal.close();
      await render(next);
      notify(msg);
    } catch (err) {
      if (modal.open && $("#autoError")) $("#autoError").textContent = err.message;
      else notify(err.message);
    } finally {
      busy = false;
    }
  }

  function save(i) {
    const v = state.versions[i];
    return send("save",{...(v?ref(v):{}),name:val("autoName"),body:val("autoBody")},0,"已保存为草稿");
  }
  function change(op,i) {
    const v = state.versions[i];
    if (confirm((op==="publish"?"确认发布":"停用将暂停关联计划，确认停用")+"「"+v.name+"」v"+v.rev+"？"))
      return send(op,ref(v),0,op==="publish"?"已发布":"已停用");
  }
  function submit(nightly) {
    return send(nightly?"plan":"run",{...ref(state.versions[val("autoVersion")]),sid:val("autoSession")},
      nightly?1:2,nightly?"已创建夜间计划":"已加入任务队列");
  }
  function plan(op,i) {
    const prompts = {cancel:"取消此计划？执行记录将保留。",trigger:"立即额外执行一次？",resume:"恢复后可能立即入队，确认恢复？"};
    if (!prompts[op] || confirm(prompts[op]))
      return send(op,{id:state.plans[i].id},op==="trigger"?2:1,op==="trigger"?"已加入任务队列":"计划已更新");
  }
  function savePolicy() {
    const body = {rev:state.rev};
    for (const key of ["start","end","load","limit"]) body[key] = Number(val("auto-"+key));
    return send("policy",body,3,"已更新租户调度策略");
  }
  return {render,show,view,edit,copy,save,change,launch,submit,plan,savePolicy,details:i=>detail(state.runs[i].job)};
})();
