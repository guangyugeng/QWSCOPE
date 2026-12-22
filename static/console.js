// The server supplies permitted forms and resource choices for this account.
const workspace = (() => {
  const groups = {
    "开发交付": ["DeliveryAI","Harness 配置","智能体运行时","沙箱模板库","工具集"],
    "评测中心": ["评测对象","数据中心","评估器中心","评估实验","场景评测","优化"],
    "身份治理": ["用户池管理","智能体身份管理","策略管理","凭据管理"],
    "服务治理": ["模型接入","网关"],
    "可观测": ["应用观测","告警管理"],
  };
  const hints = {
    DeliveryAI:"记录需求、验收标准与产物。可以调用内网模型起草计划，交付状态由负责人维护。",
    "Harness 配置":"保存指令、任务、模型与技能，直接调试或在运行时发布。检索和 ReMe 使用当前成员数据。",
    智能体运行时:"发布后固定使用所选配置版本。重新保存可升级，停用会阻止新调用与排队任务，正在执行的任务不受影响。",
    沙箱模板库:"保存语言、依赖与代码。运行使用会话绑定的内网镜像与制品源。",
    工具集:"从已登记的 MCP 白名单选择工具，实际执行还需通过当前策略。",
    评测对象:"指定内网模型或部署方登记的 HTTP 服务，均留空时自动路由。",
    数据中心:"每组 1–6 条 input / expected 样本，共计最多 2000 字符。可从已完成任务提取输入与输出，保存前请检查标准答案。",
    评估器中心:"支持 OpenJudge 字符串评分和内网模型评分。通过分数为百分制，100 表示满分才通过。",
    评估实验:"选择对象、数据与评估器后执行。可并排比较两个使用同版本数据和评估器的结果。",
    场景评测:"将业务样本作为基准集，使用 OpenJudge 逐条评分。执行会消耗内网模型 Token。",
    优化:"至少两条样本。管理员按轮次进行本地迭代，普通成员单轮优化。候选在留出集改善且通过人工评审后方可由管理员采纳。",
    用户池管理:"将已登记的租户成员加入用户池，供工具授权使用。",
    智能体身份管理:"绑定成员与可选的服务凭据引用。这里的身份用于按所有者判断 MCP 权限。",
    策略管理:"首次保存后，全租户 MCP 切换为默认拒绝。只有命中有效策略且位于部署白名单的工具可用。停用全部规则仍会拒绝访问。",
    凭据管理:"只引用部署配置中的服务，检查对应环境变量是否存在。请勿填写密钥。停用引用将阻止依赖此引用的工具策略。",
    网关:"每项服务可设置一个租户级网关。限额按过去 60 秒入队任务数计算。关闭会拒绝调用，停用规则会恢复原部署策略。",
    告警管理:"按所选时间窗口查询。P90 包含排队时间，错误率包含失败与状态未知的任务。确认后出现新结果将重新提示。",
    应用观测:"查看任务结果、调用链与耗时，普通成员仅见自己的任务。最近记录最多显示 100 条。",
    计费管理:"单价按元 / 百万 Token 折算。多模型任务归入末次记录的模型。未配置单价或未报告用量不计入估算。",
    人工评审:"为已完成的控制台任务分配管理员，点击任务可查看结果并评审。其他任务在下方查看。",
    模型接入:"服务地址与密钥由部署配置维护。选择允许进入内网路由的模型。",
  };
  const experiments=["评估实验","场景评测","优化"];
  const runnable=[...groups.开发交付,...experiments];
  let state, hours=24, selection=[];
  function menu(admin) {
    const nav={...groups};
    if(!admin) {
      delete nav.身份治理;
      delete nav.服务治理;
      nav.可观测=["应用观测"];
    }
    return nav;
  }
  const call=(op,body)=>api("console/"+op,body);
  const rec=id=>state.records.find(r=>r.id===id);
  const action=(text,method,id="",style="link")=>btn(text,"workspace."+method+"('"+id+"')",style);
  const option=(v,label,selected)=>'<option value="'+esc(v)+'" '+(selected?"selected":"")+'>'+esc(label)+'</option>';
  const title=(id)=>rec(id)?.name||id;
  const timeRange=()=>'<select aria-label="统计周期" onchange="workspace.range(this.value)">'+[1,24,168,720].map(n=>option(n,"近 "+n+" 小时",hours===n)).join("")+'</select>';
  function field(k,type,value,i) {
    const optional=k.endsWith("?"), label=k.replace(/\?$/,"");
    const attr='id="cf'+i+'" '+(optional?"":"required");
    let input;
    if(Array.isArray(type)&&typeof type[0]==="number"){
      const d=label==="通过分数"?100:label==="每分钟任务数"?60:type[0];
      input=`<input type="number" ${attr} min="${type[0]}" max="${type[1]}" value="${value??d}">`;
    }else if(Array.isArray(type)||/^[@*]/.test(type)){
      const key=type.slice(1), many=type[0]==="*";
      const items=Array.isArray(type)?type:(state.choices[key]??state.records.filter(x=>x.active&&x.kind===key).map(x=>x.id));
      input='<select '+attr+(many?' multiple size="4"':'')+'>'+
        (optional?option("","不指定",!value):"")+
        items.map(v=>option(v,title(v),many?value?.includes(v):v===value)).join("")+'</select>'+
        (!items.length?'<small>请先配置'+esc(key)+'</small>':many?'<small>按 Ctrl 或 Command 可多选</small>':'');
    }else{
      const text=type==="JSON"?JSON.stringify(value??[{input:"1+1",expected:"2"}],null,2):value;
      input='<textarea '+attr+' rows="'+(type==="JSON"?8:3)+'">'+esc(text)+'</textarea>';
    }
    return '<label>'+esc(label)+(optional?"（选填）":"")+input+'</label>';
  }
  function edit(id="",prefill=null){
    const r=rec(id), spec=r?.spec||prefill||{};
    const schema={...state.schema[page]};
    if(page==="优化"&&!admin) schema.轮次=[1,1];
    popup('<h2>'+esc(page)+' · '+(r?"保存新版本":"新建")+'</h2><p>'+hints[page]+'</p>'+
      '<form class="cf" id="cf"><label>名称<input id="cfName" required maxlength="80" value="'+esc(r?.name)+'"></label>'+
      Object.entries(schema).map(([k,t],i)=>field(k,t,spec[k.replace(/\?$/,"")],i)).join("")+
      '<p role="alert"></p><button class="blue">保存</button></form>');
    submit(async()=>{
      const config={};
      Object.entries(schema).forEach(([k,t],i)=>{
        const node=$("#cf"+i), value=node.value;
        config[k.replace(/\?$/,"")]=node.multiple?Array.from(node.selectedOptions,x=>x.value):
          node.type==="number"?Number(value):t==="JSON"?JSON.parse(value):value;
      });
      await call("save",{id,kind:page,rev:r?.rev||0,name:val("cfName"),spec:config});
      await go(page);
    });
  }
  function submit(fn){
    const form=$("#cf");
    form.onsubmit=async e=>{
      e.preventDefault();
      const button=form.querySelector("button");
      if(button.disabled)return;
      button.disabled=true;
      try{await fn()}catch(err){form.querySelector('[role=alert]').textContent=err.message}
      finally{button.disabled=false}
    };
  }
  function launch(id){
    const r=rec(id), tool=r.kind==="工具集", code=r.kind==="沙箱模板库";
    popup('<h2>'+esc(r.name)+' · v'+r.rev+'</h2><p>'+hints[r.kind]+'</p><form id="cf" class="cf">'+
      '<label>会话<select id="cfSid">'+data.sessions.map(x=>option(x.id,x.name,sid===x.id)).join("")+'</select></label>'+
      (tool?'<label>工具<select id="cfTool">'+options(r.spec.工具)+'</select></label>':'')+
      (experiments.includes(r.kind)?"":'<label>'+(tool?"参数 JSON":code?"代码":"补充输入")+'<textarea rows="6" id="cfText">'+esc(tool?"{}":r.spec.示例代码||"")+'</textarea></label>')+
      '<p role="alert"></p><button class="blue">'+(tool?"调用工具":code?"在沙箱执行":"提交任务")+'</button></form>');
    submit(async()=>{
      sid=val("cfSid");
      const result=await sendSubmission("console/launch",{id,sid,text:val("cfText"),tool:val("cfTool"),arguments:tool?JSON.parse(val("cfText")):{}});
      await go(page);
      notify("任务已提交 · "+result.id.slice(0,8));
    });
  }
  async function mutate(id,op){
    const r=rec(id), b={id,rev:r.rev,kind:r.kind};
    if(op==="rollback"){
      const n=prompt("恢复到哪个版本？当前 v"+r.rev,String(r.rev-1));
      if(!n)return;
      b.target=Number(n);
    }else if(!confirm((r.active?"停用":"启用")+"「"+r.name+"」？"))return;
    await call(op,b);
    await go(page);
  }
  async function versions(id){
    const items=await api("console/history/"+id);
    const runtime=page==="智能体运行时"?'<pre>POST /api/runtime/'+id+'/invoke\n'+esc(JSON.stringify({sid,text:"输入内容"}))+'</pre>':"";
    popup("<h2>版本记录</h2>"+runtime+items.map(v=>'<details><summary>v'+v.rev+" · "+esc(v.name)+" · "+date(v.stamp)+(v.active?"":" · 已停用")+'</summary><pre>'+esc(formatResult(v.spec))+'</pre></details>').join(""));
  }
  function describe(r){
    const text=Object.entries(r.spec).map(([k,v])=>k+" · "+(k==="样本"?v.length+" 条":Array.isArray(v)?v.join("、"):title(v))).join("　");
    return '<span class="cf-clip" title="'+esc(text)+'">'+esc(text)+'</span>';
  }
  function prerequisites(s){
    const missing=[];
    for(const [key,type] of Object.entries(state.schema[s])){
      if(typeof type!=="string"||key.endsWith("?")||!type.startsWith("@"))continue;
      const target=type.slice(1);
      if(state.schema[target]&&!state.records.some(r=>r.active&&r.kind===target))missing.push(target);
    }
    return missing.length?'<div class="row">请先创建'+missing.map(k=>goBtn(k,"link")).join("")+'</div>':"";
  }
  function registry(s){
    const items=state.records.filter(r=>r.kind===s);
    return prerequisites(s)+'<div class="row">'+action(s==="智能体运行时"?"＋ 发布运行时":"＋ 新建","edit","","blue")+
      (s==="数据中心"?action("从任务取样","sample")+action("使用基础基准集","benchmark"):"")+
      (s==="Harness 配置"?goBtn("Harness")+goBtn("智能体运行时"):"")+
      (s==="沙箱模板库"?goBtn("代码沙箱"):"")+
      (s==="工具集"&&admin?goBtn("MCP 接入"):"")+
      '<div class="grow"></div><input type="search" aria-label="筛选资源" placeholder="按名称或配置筛选" oninput="workspace.search(this.value)"></div>'+
      '<div id="cfTable">'+table("名称/版本 配置 状态 更新时间 操作",items.map(r=>[
        '<b>'+esc(r.name)+'</b><br><small>v'+r.rev+' · '+r.id.slice(0,8)+'</small>',describe(r),
        (r.active?'<span class="green">已启用</span>':'已停用')+' '+esc(r.binding),date(r.stamp),
        (r.active&&runnable.includes(s)?action("运行","launch",r.id):"")+action("编辑","edit",r.id)+action("历史","versions",r.id)+
        action(r.active?"停用":"启用","toggle",r.id)+(r.rev>1?action("回滚","rollback",r.id):"")
      ]))+'</div>';
  }
  const trace=id=>btn("详情","detail('"+id+"')","link");
  function history(s){
    const review=s==="人工评审";
    const rows=state.runs.filter(x=>review?x.status==="done":x.kind===s);
    return '<h2>'+(review?"评审队列":"运行记录")+'</h2>'+
      table("名称 版本 提交时间 状态 通过数 评审 操作",rows.map(x=>[
        esc(x.name), "v"+x.rev,date(x.created),esc(labels[x.status]),x.total?x.passed+" / "+x.total:"—",
        esc([x.reviewer,x.verdict].filter(Boolean).join(" · ")||"—"),
        trace(x.id)+(review?(x.verdict?"":action("分配","assign",x.id)):x.total?action("加入对比","compare",x.id):"")
      ]))+'<div id="comparison"></div>';
  }
  function compare(id){
    const x=state.runs.find(v=>v.id===id);
    if(!selection.length){selection=[x];$("#comparison").textContent="已选 "+x.name+"，请选择另一条记录。";return}
    const a=selection[0];selection=[];
    if(a.id===id||["dataset","datasetRev","grader","graderRev"].some(k=>a[k]!==x[k])){
      $("#comparison").textContent="请重新选择两条数据集与评估器版本一致的不同记录。";return;
    }
    $("#comparison").innerHTML=table("实验 通过率 Token 结果",[a,x].map(r=>[esc(r.name)+" · v"+r.rev,(r.passed/r.total*100).toFixed(1)+"%",r.used??"—",trace(r.id)]));
  }
  function assign(id){
    popup('<h2>分配评审人</h2><form id="cf"><select id="reviewer">'+options(state.reviewers)+'</select><p role="alert"></p><button class="blue">分配</button></form>');
    submit(async()=>{await call("assign",{id,reviewer:val("reviewer")});await go(page)});
  }
  function benchmark(){
    edit("",{样本:[{input:"只回复 17 加 25 的结果。",expected:"42"},
      {input:"仅提取订单编号。订单编号 A-103，状态待发货。",expected:"A-103"},
      {input:"按时间先后排列 3 月、1 月、2 月，仅返回逗号分隔的数字。",expected:"1,2,3"}]});
  }
  function sample(){
    const pool=data.jobs.filter(x=>x.status==="done"&&x.u===data.u);
    if(!pool.length)return notify("暂无已完成的个人任务");
    popup('<h2>选择一条轨迹</h2><form id="cf"><select id="pick">'+pool.map(x=>option(x.id,x.kind+" · "+x.preview)).join("")+'</select><p role="alert"></p><button class="blue">提取样本</button></form>');
    submit(async()=>{
      const job=await api("job/"+val("pick"));
      edit("",{样本:[{input:JSON.parse(job.body).text,expected:job.output}]});
    });
  }
  function imports(){
    popup('<h2>导入'+esc(page)+'</h2><p>粘贴 JSON 数组，每次最多 100 条。会话仅导入名称。</p><form id="cf"><textarea id="importRows">'+
      (page==="会话管理"?'[{"name":"会话名称"}]':'[{"name":"名称","body":"内容"}]')+'</textarea><p role="alert"></p><button class="blue">导入</button></form>');
    submit(async()=>{await call("import",{kind:page,items:JSON.parse(val("importRows"))});await go(page)});
  }
  function metricsView(s){
    if(s==="计费管理"){
      return cards({"已计价部分（元）":state.costs.reduce((n,x)=>n+(x.amount||0),0).toFixed(6),"报告 Token":state.summary.Token,"缺失用量":state.summary.缺失用量})+
        '<div class="row"><select id="rateModel" onchange="workspace.updateRate()">'+options(data.models)+'</select>'+
        '<input type="number" id="cfRate" placeholder="元 / 百万 Token" value="'+esc(state.rates[data.models[0]])+'">'+action("保存单价","rate")+'</div>'+
        table("模型 类型 任务数 Token 单价 折算金额",state.costs.map(x=>[esc(x.model),esc(x.kind),x.任务数,x.Token,x.rate??"—",x.amount??"—"]));
    }
    const alerts=state.alerts.length?'<h2>告警事件</h2>'+table("规则 等级 范围 指标 当前值 阈值 操作",state.alerts.map(x=>[esc(x.name),x.级别,x.范围,x.指标,x.value,x.阈值,x.ack?esc(x.ack)+" 已确认":action("确认","ack",x.id)])):'';
    if(s==="告警管理")return alerts||'<p>此时间窗口内没有触发告警。</p>';
    return cards(state.summary)+alerts+'<h2>调用明细</h2>'+table("任务 用户 类型 状态 耗时 Token 链路",state.recent.map(x=>[date(x.created),esc(x.u),esc(x.kind),labels[x.status],Math.round((x.updated-x.created)*1000)+" ms",x.used??"—",trace(x.id)]));
  }
  async function render(s){
    const result=await api("console/state?hours="+hours);
    if(page!==s)return;
    state=result;selection=[];
    const timed=["告警管理","应用观测","计费管理"].includes(s);
    main.innerHTML='<div class="cp"><div class="row"><h1>'+esc(s)+'</h1><div class="grow"></div>'+
      (timed?timeRange():"")+btn("刷新","go(page)")+'</div><p class="notice">'+esc(hints[s])+'</p>'+
      (timed?metricsView(s):"")+(state.schema[s]?registry(s):"")+
      (runnable.includes(s)||s==="人工评审"?history(s):"")+
      (s==="人工评审"?'<h2>全部已完成任务</h2>'+jobs(data.jobs.filter(x=>x.status==="done")):"")+'</div>';
  }
  return {menu,render,versions,edit,launch,assign,compare,sample,benchmark,imports,
    toggle:id=>mutate(id,"toggle"),rollback:id=>mutate(id,"rollback"),
    range:n=>{hours=Number(n);return go(page)},
    ack:async id=>{await call("ack",{id});await go(page)},
    updateRate:()=>{$("#cfRate").value=state.rates[val("rateModel")]??""},
    rate:async()=>{if(!val("cfRate"))return notify("请填写单价");await call("rate",{model:val("rateModel"),rate:Number(val("cfRate"))});await go(page)},
    search:q=>document.querySelectorAll("#cfTable tr:not(:first-child)").forEach(row=>{row.hidden=!row.textContent.toLowerCase().includes(q.toLowerCase())})
  };
})();
