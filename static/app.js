const $ = (s) => document.querySelector(s),
  main = $("main"),
  modal = $("dialog"),
  esc = (x) =>
    String(x ?? "").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";"),
  val = (id) => $("#" + id)?.value || "",
  options = (list, v) =>
    list
      .map(
        (i) =>
          "<option " + (v === i ? "selected" : "") + ">" + esc(i) + "</option>",
      )
      .join(""),
  btn = (s, f, c = "") =>
    '<button class="' + c + '" onclick="' + f + '">' + s + "</button>",
  date = (n) => new Date(n * 1000).toLocaleString("zh-CN"),
  kinds = ["智能体", "技能", "记忆库", "知识库", "SOP", "评测集", "代码草稿"],
  labels = {
    queued: "排队中",
    running: "运行中",
    done: "完成",
    error: "失败",
    cancelled: "已取消",
    unknown: "待核对",
  };
let data,
  sid = "",
  page = "首页",
  timer,
  tipTimer,
  active = "",
  admin = false;
const goBtn = (s, c = "") => btn(s, "go('" + s + "')", c);
function notify(s) {
  clearTimeout(tipTimer);
  $("#toast").textContent = s;
  $("#toast").hidden = false;
  tipTimer = setTimeout(() => ($("#toast").hidden = true), 3800);
}
// A key identifies a single submit action. Only an unconfirmed request keeps it.
const unconfirmed = new Map();
let navigation = 0, presetVersion = 0;
let submitting = false, detailVersion = 0, listVersion = 0;
async function api(path, body, key) {
  const headers = {
    Authorization: "Bearer " + (sessionStorage.token || ""),
    "Content-Type": "application/json",
  };
  if (key) headers["Idempotency-Key"] = key;
  const timed = /^(state|docs)([?\/]|$)/.test(path) || key || path === "submissions/lookup" || path === "cancel" || path.startsWith("job/") || path.startsWith("jobs?");
  const controller = timed ? new AbortController() : null;
  const timeout = controller && setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch("/api/" + path, {
      method: body ? "POST" : "GET", headers, body: JSON.stringify(body),
      signal: controller?.signal,
    });
    const res = await response.json().catch(() => null);
    if (!response.ok) {
      if (response.status === 401 || (response.status === 403 && path.split("?")[0] === "state")) login();
      const message = typeof res?.detail === "string" ? res.detail :
        response.status === 422 ? "参数无效，请检查输入" : "服务返回错误 " + response.status;
      throw Object.assign(Error(message), {status:response.status});
    }
    if (res === null || (key && !res.id)) throw Error("未收到有效的服务响应");
    return res;
  } catch (error) {
    if (error.name === "AbortError") throw Error("请求超时，请核对任务状态");
    if (error instanceof TypeError) throw Error("网络连接中断，请检查内网服务");
    throw error;
  } finally {
    if (timeout) clearTimeout(timeout);
  }
}

// Persist only random identifiers. Prompts and tool arguments stay out of storage.
function pendingKeys() {
  return (sessionStorage.pendingJobs || "").split(",").filter(k => /^[a-f0-9]{32}$/.test(k));
}

function forgetSubmission(key) {
  sessionStorage.pendingJobs = pendingKeys().filter(k => k !== key).join(",");
  for (const [payload, value] of unconfirmed)
    if (value === key) unconfirmed.delete(payload);
  showReceipts();
}

function showReceipts() {
  const panel = $("#receipts");
  if (!panel) return;
  panel.innerHTML = pendingKeys().map(key =>
    '<div class="row"><span role="status">提交 ' + key.slice(0, 8) + ' 尚未确认</span>' +
    btn("核对提交", "checkReceipt(this,'" + key + "')", "blue") +
    btn("移除提示", "dismissReceipt('" + key + "')", "link") + '</div>'
  ).join("");
}

function dismissReceipt(key) {
  if (confirm("移除提示不会取消任务。下次提交会新建任务，可能重复消耗算力。确认移除？"))
    forgetSubmission(key);
}

async function checkReceipt(button, key) {
  button.disabled = true;
  const status = button.parentElement.querySelector("span");
  status.textContent = "正在核对提交记录…";
  try {
    const result = await api("submissions/lookup", {key});
    if (!button.isConnected || !pendingKeys().includes(key)) return;
    if (result.state === "unconfirmed") {
      status.textContent = "暂未查到回执，原请求可能仍在处理，请稍后再核对。";
      return;
    }
    if (!result.id || !["job", "timer", "removed"].includes(result.state))
      throw Error("未收到有效回执");
    if (result.state === "job") {
      await detail(result.id);
    } else if (result.state === "timer") {
      await go("定时任务");
      notify("定时任务已创建 · " + result.id.slice(0, 8));
    } else notify("原记录已移除，没有重新创建");
    forgetSubmission(key);
  } catch (error) {
    status.textContent = "核对失败 · " + error.message;
  } finally {
    button.disabled = false;
  }
}

async function sendSubmission(path, body) {
  const owner = sessionStorage.token;
  const payload = JSON.stringify([path, body]);
  let key = unconfirmed.get(payload);
  const previouslyUnconfirmed = !!key;
  if (!key) {
    const pending = pendingKeys();
    if (pending.length && !confirm("尚有未确认的提交，可先回首页核对。确定另建独立任务并可能再次消耗算力？"))
      throw Error("未提交新任务，请回首页核对提交记录");
    key = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
    sessionStorage.pendingJobs = [...pending, key].join(",");
    unconfirmed.set(payload, key);
  }
  for (let attempt = 0; attempt < 2; attempt++) {
    if (sessionStorage.token !== owner) throw Error("登录身份已改变，请重新查看任务");
    try {
      const result = await api(path, body, key);
      if (sessionStorage.token !== owner) throw Error("登录身份已改变");
      forgetSubmission(key);
      return result;
    } catch (error) {
      if (sessionStorage.token !== owner) throw Error("登录身份已改变，请重新查看任务");
      if (error.status && error.status < 500 && error.status !== 408) {
        // A proxy refusal on replay cannot disprove an earlier commit.
        if (!attempt && !previouslyUnconfirmed) {
          forgetSubmission(key);
          throw error;
        }
        showReceipts();
        throw Error("重发未获确认（HTTP " + error.status + "），请在首页核对原提交。");
      }
      if (attempt) {
        showReceipts();
        throw Error("提交结果未确认，请在首页核对提交。当前页面原样重发会复用提交编号。");
      }
    }
  }
}

async function submitJob(body, path = "jobs") {
  if (submitting) return;
  submitting = true;
  const origin = page, owner = sessionStorage.token, generation = listVersion;
  const buttons = document.querySelectorAll(
    'button[onclick^="run("],button[onclick^="retryJob("],button[onclick="writeCode()"],button[onclick="invokeTool()"]'
  );
  buttons.forEach(button => button.disabled = true);
  try {
    const result = await sendSubmission(path, body);
    if (sessionStorage.token !== owner) return;
    if (page !== origin || generation !== listVersion) return notify("已提交，请在任务记录中查看");
    if (body.nightly) await go("定时任务");
    else await detail(result.id);
  } catch (error) {
    if (modal.open && $("#jobFeedback")) $("#jobFeedback").textContent = error.message;
    else notify(error.message);
  } finally {
    submitting = false;
    buttons.forEach(button => button.disabled = false);
  }
}
window.onunhandledrejection = (e) => {
  if (modal.open) modal.close();
  notify(e.reason.message);
};
function login() {
  if(typeof Office!=="undefined") Office.leave();
  clearTimeout(timer);
  navigation++;
  unconfirmed.clear();
  stopDetail();
  listVersion++;
  sessionStorage.clear();
  modal.close();
  $("header").innerHTML = $("nav").innerHTML = "";
  main.innerHTML = `<form class="box login" onsubmit="event.preventDefault();sessionStorage.token=val('token');go(location.pathname==='/admin'?'租户总览':'首页')"><h1><span class=accent>◢ AgentOps</span> · ${location.pathname === "/admin" ? "管理端" : "工作台"}</h1><p>使用本机服务签发的访问令牌进入租户空间</p><input id=token type=password autocomplete=off placeholder="访问令牌" required><button class=primary>进入控制台 →</button><p><a href="/account">多租户账号登录</a>　<a href="/platform">平台管理</a></p></form>`;
}
function popup(s) {
  modal.classList?.remove("mt");
  modal.innerHTML = btn("关闭", "modal.close()", "link") + s;
  if (!modal.open) modal.showModal();
}
function stopDetail() {
  clearTimeout(timer);
  active = "";
  detailVersion++;
}
modal.onclose = () => {
  if (!modal.open) stopDetail();
};
function table(cols, rows) {
  return (
    "<div class=scroll><table><tr>" +
    cols
      .split(" ")
      .map((x) => "<th>" + x + "</th>")
      .join("") +
    "</tr>" +
    rows
      .map(
        (r) => "<tr>" + r.map((x) => "<td>" + x + "</td>").join("") + "</tr>",
      )
      .join("") +
    "</table></div>" +
    (!rows.length ? "<p class=center>暂无记录</p>" : "")
  );
}
function cards(o) {
  return (
    "<div class=grid>" +
    Object.entries(o)
      .map(
        ([k, v]) =>
          "<article><small>" +
          k +
          "</small><b>" +
          esc(v ?? 0) +
          "</b></article>",
      )
      .join("") +
    "</div>"
  );
}
async function go(s) {
  if(page==="办公文档" && typeof Office!=="undefined" && !Office.leave(true)) return;
  stopDetail();
  listVersion++;
  modal.close();
  const version = ++navigation;
  const choices = s === "Harness" ? "all" : s === "应用广场" ? "agents" :
    s === "首页" || s === "租户总览" ? "skills" : "none";
  const path = "state?summary=true&choices=" + choices + "&timers=" + (s === "定时任务");
  let state = await api(path);
  if (version !== navigation) return;
  if (!state.sessions.length) {
    await api("session", { name: "初始会话" });
    if (version !== navigation) return;
    state = await api(path);
    if (version !== navigation) return;
  }
  data = state;
  admin = data.admin && location.pathname != "/user";
  if (!admin && s === "租户总览") s = "首页";
  page = s;
  if (!data.sessions.some((x) => x.id === sid)) sid = data.sessions[0].id;
  $("header").innerHTML =
    `<div><button onclick="document.body.classList.toggle('fold')">☰</button><strong><span class=accent>◢</span> AgentOps</strong><span class=role>${admin ? "管理端" : "用户端"}</span>${data.admin ? btn(admin ? "进入用户端" : "进入管理端", "location.href='/" + (admin ? "user" : "admin") + "'") : ""}<div class=grow></div><span class=wide>${esc(data.label||data.t)}　/　${esc(data.u)}</span>${btn("切换租户","enterprise.switcher()")}${btn("退出", "login()")}</div>`;
  let groups = {
    "": ["首页", "办公文档", "代码沙箱", "应用广场", "我的任务"],
    个人工作区: [
      "Harness",
      "智能体",
      "技能",
      "会话管理",
      "记忆库",
      "知识库",
      "代码草稿",
      "SOP",
      "定时任务",
    ],
    质量与成本: ["评测集", "评测", "Token 节省", "链路排障"],
  };
  if (admin)
    groups = {
      "": ["租户总览", "首页", "办公文档", "代码沙箱", "应用广场", "我的任务"],
      管理配置: [
        "沙箱制品源",
        "AgentLoop RSI",
        "SOP 与夜间调度",
        "模型路由",
        "身份与权限",
        "运行时与网关",
        "MCP 接入",
        "沙箱模板",
      ],
      ...Object.fromEntries(Object.entries(groups).slice(1)),
      监控: ["人工评审", "计费管理", "Grafana", "审计日志"],
    };
  if (typeof enterprise!=="undefined") {
    if(admin) groups["管理配置"].unshift("组织与权限");
    if(data.grants?.includes("files"))groups[""].push("文件空间");
    if(data.grants?.includes("shared"))groups[""].push("共享智能体");
  }
  const extra=workspace.menu(admin);
  const navGroups={"":groups[""],...extra,...groups};
  const can=key=>!data.grants||data.grants.includes(key);
  const required={"办公文档":"files","代码沙箱":"sandbox","代码草稿":"sandbox","Harness":"design","技能":"design","智能体":"design","SOP":"design","定时任务":"schedule","记忆库":"knowledge","知识库":"knowledge","评测":"evaluate","评测集":"evaluate","应用广场":"design"};
  $("nav").innerHTML=Object.entries(navGroups).map(([h,items])=>{
    if((h==="开发交付"&&!can("design"))||(h==="评测中心"&&!can("evaluate")))return "";
    items=items.filter(x=>!required[x]||can(required[x]));
    if(!items.length)return "";
    const links=items.map(x=>goBtn(x,x===page?"on":"")).join("");
    return h ? `<details ${items.includes(page)||h==="开发交付"?"open":""}><summary>${h}</summary>${links}</details>` : links;
  }).join("");
  document.body.classList.remove("fold");
  main.scrollTop = 0;
  if (s==="组织与权限"||s==="共享智能体"||s==="文件空间")return enterprise.render(s);
  if ((Object.values(extra).flat().includes(s) && s!=="模型接入") ||
      (admin && ["人工评审","计费管理"].includes(s))) return workspace.render(s);
  const d = data,
    p = d.policy,
    z = d.totals,
    used = z.used || 0,
    saved = z.saved || 0;
  let body = "",
    title = "<h1>" + s + "</h1>",
    session = `<div class=row><span>会话</span><select onchange="sid=this.value">${d.sessions.map((x) => '<option value="' + x.id + '" ' + (x.id === sid ? "selected" : "") + ">" + esc(x.name) + " · v" + x.rev + "</option>").join("")}</select>${btn("＋ 新建会话", "createSession()")}</div>`;
  const modes=["检索","模型","SOP","AgentScope","ReMe","MCP"].filter(x=>x==="MCP"?can("tool"):can("knowledge")&&(["检索","ReMe"].includes(x)||can("model")));
  if (s === "办公文档") return Office.start();
  const form = !modes.length ? '<p>当前角色未授权对话或检索，请通过侧栏使用已授权功能。</p>' : `<div class=ask>
    <textarea id=text maxlength="12000" aria-label="任务内容" placeholder="输入关键词查找知识库，或选择已接入的内网服务执行任务"></textarea>
    <div class=row>
      <select id=kind aria-label="执行方式" onchange="updateMode()">${options(modes)}</select>
      <span id=modeStatus class=grow aria-live="polite"></span>
      ${btn("运行 →", "run()", "blue")}
    </div>
    <div id=modelOptions hidden>
      <div class=row>
        <select id=task aria-label="路由任务">${options(["auto", "chat", "code", "plan", "review"])}</select>
        <select id=skill aria-label="附加技能"><option value="">不附加技能</option>${options(d.docs.filter((x) => x.kind === "技能").map((x) => x.name))}</select>
        <label><input type=checkbox id=complex>复杂任务</label>
        <label><input type=checkbox id=single onchange="updateMode()">单次提问</label>
        <label><input type=checkbox id=cache onchange="updateMode()">精确缓存</label>
        <label id=rememberLabel><input type=checkbox id=remember>回复存入记忆库</label>
      </div>
      <small id=contextHint></small>
    </div>
  </div>`;
  if (s === "Harness") {
    body =
      session +
      '<div class=box><h2>智能体调试</h2><p>从已保存的指令模板开始，选择技能与模型类型后运行。</p><select id=preset onchange="applyPreset(this.value)"><option value="">选择智能体</option>' +
      d.docs
        .filter((x) => x.kind === "智能体")
        .map((x) => '<option value="' + x.id + '">' + esc(x.name) + "</option>")
        .join("") +
      "</select>" +
      form +
      btn("保存当前指令", "saveAgent()") +
      "</div>";
    main.innerHTML = title + goBtn("Harness 配置") + goBtn("智能体运行时") + body;
    $("#kind").value = "AgentScope";
    updateMode();
    return;
  } else if (s === "MCP 接入") {
    body =
      session +
      "<div class=box><h2>已授权工具</h2><p>服务地址与工具白名单由内网部署配置维护。</p><select id=tool>" +
      options(d.tools || []) +
      "</select><textarea id=args>{}</textarea>" +
      btn("执行工具", "invokeTool()", "primary") +
      "</div>";
  } else if (s === "沙箱模板") {
    body =
      table(
        "镜像 可用环境",
        d.options.OCI.map((x) => [esc(x), "按镜像内实际安装的解释器运行"]),
      ) +
      goBtn("沙箱制品源") +
      goBtn("代码沙箱");
  } else if (s === "首页") {
    main.innerHTML = `<div class=dots><div class=notice>当前租户　${esc(d.t)}　·　登记与内置服务共 ${d.services.length} 项　·　策略 v${d.rev}　 ${admin ? goBtn("沙箱制品源", "link") : ""}</div><div class=home><h1 class=center><span class=accent>AgentOps</span>　智能体工作台</h1><div id=receipts></div>${session + form}<div class=row>${(can("schedule")&&modes.length?btn("添加为夜间任务", "run(true)"):"") + (can("design")?goBtn("应用广场"):"") + (can("files")?goBtn("办公文档"):"") + (can("sandbox")?goBtn("代码沙箱"):"")}</div><h2 class=updates>最近任务</h2><div id=recentJobs>${jobs(d.jobs.filter((x) => x.u === d.u).slice(0, 5))}</div></div></div>`;
    showReceipts();
    updateMode();
    return;
  } else if (s === "代码沙箱") {
    title += btn("工作区管理", "showSandboxes()", "link");
    body =
      session +
      `<div class=row><select id=lang onchange="editCode()">${options(["Python", "Node.js", "Java"])}</select><input class=grow id=deps placeholder="依赖用空格分隔，如 requests==2.32.5">${btn("内网模型写代码", "writeCode()") + btn("下载", "downloadCode()") + btn("保存草稿", "draft()") + btn("运行代码", "run(false,'代码')", "blue")}</div><div id=editor></div><p>依赖格式为 包名==版本、包名@版本 或 group:artifact:版本。同一会话、语言和网络权限可复用工作区，保留临时文件和已安装依赖。新会话从空白环境开始。请及时导出重要文件。</p>`;
  } else if (s === "应用广场") {
    return showGallery();
  } else if (kinds.includes(s)) {
    body =
      (s==="记忆库"?session+'<div class=box><h2>ReMe · 跨会话召回</h2><p>按当前成员的记忆匹配相关内容，最多返回 5 条。删除记忆不会清除原会话。</p><div class=row><input class=grow id=text placeholder="输入问题或关键词">'+btn('检索记忆',"run(false,'ReMe')",'blue')+'</div></div>':'')+
      btn("＋ 新建" + s, "newDoc()", "primary") +
      '<div id="docList" aria-live="polite"></div>';
  } else if (s === "会话管理")
    body =
      session +
      table(
        "名称 策略 历史",
        d.sessions.map((x) => [
          esc(x.name),
          "v" + x.rev,
          btn("查看任务", "sid='" + x.id + "';go('我的任务')"),
        ]),
      );
  else if (s === "定时任务")
    body =
      "<p>每日低峰窗口 " +
      p.start +
      " 时至 " +
      p.end +
      " 时，北京时间。仅在负载低于 " +
      p.load +
      "% 时入队。</p>" +
      goBtn("首页") +
      table(
        "类型 内容 状态 最近入队日 操作",
        d.timers.map((x) => [
          esc(x.kind ?? JSON.parse(x.body).kind),
          esc(x.preview ?? JSON.parse(x.body).text.slice(0, 60)),
          !x.enabled ? "已暂停" : esc(x.problem || "已启用"),
          esc(x.last || "等待"),
          btn("取消", "removeItem('timers','" + x.id + "')"),
        ]),
      );
  else if (s === "评测" || s === "AgentLoop RSI") {
    const judge=s==="评测"
    body=session+(judge?
       '<div class=box><div class=row><select id=kind>'+options(['OpenJudge','批量评测','提示词优化','评测'])+'</select><select id=method><option value="exact_match">精确匹配</option><option value="char_overlap">字符重叠</option><option value="word_overlap">词项重叠</option></select></div><p>OpenJudge 单条评分无需模型。批量评测与提示词优化使用内网模型，按满分统计通过。旧版“评测”只比较文本。</p></div>':
       '<div class=box><h2>优化方式</h2><div class=row><select id=kind onchange="modeHelp()"><option value="本地迭代">内网本地迭代 · OpenJudge</option><option value="RSI" '+(p.rsi&&d.verified?'':'disabled')+'>AgentLoop 官方 SDK · 预运行</option></select><label id=roundLabel>轮数 <select id=rounds>'+options(['1','2','3'],'2')+'</select></label>'+goBtn('沙箱制品源')+'</div><p>AgentLoop 控制面 '+(p.rsi&&d.verified?'已启用，实际状态以查询为准':'未启用，需核验内网控制面并开启策略')+'</p><p id=modeInfo>本地模式用前半样例训练，剩余样例只作最终验证。候选须经人工评审，不自动发布。</p></div>')+
       '<textarea id=text placeholder="实际输出或待优化指令"></textarea><textarea id=expected placeholder="参考答案或 JSON 样例"></textarea><p id=hint>批量与优化示例　<code>[{"input":"一加一","expected":"2"},{"input":"二加二","expected":"4"}]</code></p><div class=row>'+
       btn("立即执行","run()","primary")+btn("低峰执行","run(true)")+'</div><h2>近期任务</h2>'+jobs(d.jobs.filter(x=>(judge?['OpenJudge','批量评测','评测','提示词优化']:['本地迭代','RSI']).includes(x.kind)).slice(0,8))
  } else if (s === "SOP 与夜间调度" && admin) {
    return automation.render();
  } else if (s === "沙箱制品源") {
    body =
      "<div class=box><h2>会话策略 v" +
      d.rev +
      "</h2><p>由部署配置提供租户可选源。保存后新建会话生效。</p>" +
      Object.entries(d.options)
        .map(
          ([k, v]) =>
            "<label>" +
            k +
            "　<select id=" +
            k +
            ">" +
            options(["", ...v], p[k]) +
            "</select> " +
            (!v.length ? "未登记" : "") +
            "</label>",
        )
        .join("") +
      "<label><input id=rsi type=checkbox " +
      (p.rsi ? "checked" : "") +
      (!d.verified ? " disabled" : "") +
      "> 内网 AgentLoop RSI</label>" +
      btn("保存策略", "savePolicy()", "primary") +
      "</div>";
  } else if (s === "身份与权限")
    body =
      btn("签发或重置用户令牌", "member()", "primary") +
      table(
        "用户 角色",
        d.members.map((x) => [esc(x.u), x.admin ? "租户管理员" : "成员"]),
      );
  else if (s === "审计日志")
    body = table(
      "用户 事件 时间",
      d.audit.map((x) => [esc(x.u), esc(x.action), date(x.at)]),
    );
  else if (s === "运行时与网关")
    body = table(
      "组件 服务配置",
      [
        "gateway",
        "sandbox",
        "MCP",
        "ReMe",
        "AgentScope",
        "OpenJudge","OpenTelemetry",
        "RSI",
      ].map((x) => [
        x,
        ({ReMe:"本地 BM25 召回",OpenJudge:"本地评分器",OpenTelemetry:d.exporting?"本地记录 + 内网 OTLP 已配置":"本地记录"})[x] || (d.services.includes(x) ? "已登记，连通性请查调用链" : "未登记"),
      ]),
    );
  else if (s === "模型路由" || s === "模型接入")
    body =
      "<p>按任务类型、复杂度、上下文和预算筛选内网模型，选择符合条件的最低成本候选。</p>" +
      table(
        "允许的内网模型 启用",
        d.models.map((x) => [
          esc(x),
          '<input type=checkbox class=route value="' +
            esc(x) +
            '" ' +
            ((p.enabled || d.models).includes(x) ? "checked" : "") +
            ">",
        ]),
      ) +
      btn("保存路由", "routes()", "primary");
  else if (s === "Grafana")
    body =
      '<p>Prometheus 使用租户管理员 Bearer 令牌采集 /metrics，然后导入面板。</p><a href="/Grafana-AgentOps.json" download>下载 Grafana 面板</a>' +
      btn("读取实时指标", "metrics()");
  else if (s === "Token 节省")
    body =
      cards({
        已报告消耗: used,
        缓存避免用量: saved,
        节省比例: ((100 * saved) / Math.max(1, used + saved)).toFixed(1) + "%",
        未报告用量: z.missing,
      }) +
      "<p>以命中相同输入时首次调用返回的 Token 为基线。未报告用量不计入比例。</p>" +
      jobs(d.jobs.filter((x) => x.used || x.saved));
  else if (s === "租户总览")
    body =
      cards({
        任务总数: z.n,
        失败任务: z.errors,
        "实际报告 Token": used,
        "缓存节省 Token": saved,
      }) +
      "<div class=row>" +
      ["沙箱制品源", "AgentLoop RSI", "模型路由", "链路排障"]
        .map((x) => goBtn(x))
        .join("") +
      "</div>" +
      jobs(d.jobs.slice(0, 10));
  else if (s === "我的任务") {
    main.innerHTML = title + session.replace("sid=this.value", "sid=this.value;loadJobs()") +
      btn("刷新", "loadJobs()") + '<div id=sessionJobs></div>';
    return loadJobs();
  } else body = btn("刷新", "go(page)") + jobs(d.jobs);
  if (["技能","记忆库","知识库","会话管理","智能体","评测集"].includes(s))
    title+=btn("批量导入","workspace.imports()")+" ";
  main.innerHTML = title + body;
  if (kinds.includes(s)) return loadDocs();
  if (s === "代码沙箱") editCode();
}
let sessionRows = [], nextCursor = "";
function renderSessionJobs() {
  const target = $("#sessionJobs");
  if (!target) return;
  target.innerHTML = jobs(sessionRows) + (nextCursor ? btn("加载更早任务", "loadJobs(true)") : "");
}
async function loadJobs(append = false) {
  const version = ++listVersion;
  const target = $("#sessionJobs");
  if (!append) {
    sessionRows = [];
    nextCursor = "";
    target.textContent = "正在读取任务…";
  }
  const cursor = append ? nextCursor : "";
  try {
    const result = await api("jobs?sid=" + encodeURIComponent(sid) + "&before=" + encodeURIComponent(cursor));
    if (version !== listVersion) return;
    sessionRows = append ? sessionRows.concat(result.items) : result.items;
    nextCursor = result.before;
    renderSessionJobs();
  } catch (error) {
    if (version !== listVersion) return;
    if (!append) target.textContent = "任务读取失败，请点击刷新。";
    notify(error.message);
  }
}
function jobs(rows) {
  return table(
    "提交时间 类型 用户 状态 模型 结果 详情",
    rows.map((x) => [
      esc(date(x.created)), esc(x.kind), esc(x.u),
      "<span class=" + x.status + ">" + labels[x.status] + "</span>",
      esc(x.model || "—"),
      esc(x.preview.slice(0, 42)),
      btn("查看 →", "detail('" + x.id + "')", "link"),
    ]),
  );
}
function sopProgress(job, detail) {
  if (job.kind !== "SOP") return "";
  const steps = job.text.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/).filter(x=>x.trim());
  const calls = detail.trace.filter(span=>span.layer === "Model");
  return "<h3>SOP 步骤</h3>" + table("序号 指令 模型调用 耗时", steps.map((step, i) => {
    const call = calls[i];
    const status = call ? (call.status === "ok" ? "完成" : "失败") :
      (i === calls.length && detail.status === "running" ? "处理中" : "未执行");
    return [i+1, esc(step), status, call ? call.ms.toFixed(2)+" ms" : "—"];
  }));
}

function updateJobRow(x, kind) {
  const row = {id:x.id, sid:x.sid, u:x.u, status:x.status, created:x.created, kind,
    model:x.model, preview:(x.output || "").slice(0, 80), used:x.used, saved:x.saved};
  const upsert = rows => [row, ...rows.filter(item => item.id !== row.id)]
    .sort((a, b) => b.created - a.created || b.id.localeCompare(a.id));
  data.jobs = upsert(data.jobs).slice(0, 100);
  if (page === "首页" && $("#recentJobs"))
    $("#recentJobs").innerHTML = jobs(data.jobs.filter(item => item.u === data.u).slice(0, 5));
  if (page === "我的任务" && x.sid === sid && x.u === data.u) {
    sessionRows = upsert(sessionRows);
    renderSessionJobs();
  }
}

function pollDetail(id, status, version, delay, message) {
  timer = setTimeout(() => {
    if (version !== detailVersion || !modal.open) return;
    if (document.hidden) {
      pollDetail(id, status, version, 4000, message);
      return;
    }
    detail(id, Math.min(8000, Math.round(delay * 1.5)), message, status);
  }, delay);
}

async function detail(id, delay = 850, message = "", previous = "") {
  clearTimeout(timer);
  const version = ++detailVersion;
  if (active !== id) popup("<p>正在读取任务…</p>");
  active = id;
  let x;
  try {
    x = await api("job/" + id + (previous ? "?if_status=" + previous : ""));
  } catch (error) {
    if (version !== detailVersion || !modal.open) return;
    popup('<p role=alert>读取失败 · ' + esc(error.message) + '</p>' +
      btn("重新读取", "detail('" + id + "')"));
    return;
  }
  if (version !== detailVersion || !modal.open) return;
  if (x.unchanged) {
    pollDetail(id, x.status, version, delay, message);
    return;
  }
  const j = JSON.parse(x.body);
  updateJobRow(x, j.kind);
  const waiting = ["queued", "running"].includes(x.status);
  const fallback = {queued:"等待工作进程领取，可取消排队。",running:"任务执行中，请勿重复提交。",
    cancelled:"已取消排队，没有执行本次任务。",done:"任务已完成，没有返回正文。"};
  popup(
    "<h2>" +
      esc(j.kind) +
      " · " +
      labels[x.status] +
      "</h2><small>Trace　" +
      id +
      "　" +
      date(x.created) +
      '</small><p id="jobFeedback" role="status">' + esc(message) + '</p>' +
      (x.workspace_mode ? "<p>AgentScope 工作区 · " + esc({
        created: "新建", reused: "复用", restored: "已恢复连接",
        recreated: "原沙箱已失效，已新建工作区，原临时文件可能丢失"
      }[x.workspace_mode]) + "</p>" : "") + "<pre>" +
      esc(formatResult(x.output || fallback[x.status] || "请核对任务状态")) +
      "</pre>" +
      (j.kind==="RSI"&&x.status==="done"&&admin?'<p>本地提交完成，远端结果请查询</p>'+btn('查询 AgentLoop 进度','checkRemote()','blue')+'<pre id=remote></pre>':'')+
      (admin&&['本地迭代','提示词优化'].includes(j.kind)&&x.status==='done'&&x.reviews.at(-1)?.verdict==='通过'&&JSON.parse(x.output).improved?btn('保存候选为新智能体','adopt()','primary'):'')+
      sopProgress(j, x) +
      (x.usage ? `<p>${j.context_mode === "single" ? "单次提问" : "连续对话"} · 模型调用尝试 ${x.usage.attempts} 次 · 缓存命中 ${x.usage.hits} 次<br>提交给模型适配器的提示词共 ${x.usage.input_bytes} 字节</p>` : "") +
      cards({ "报告 Token": x.used ?? "未知", "缓存避免 Token": x.saved }) +
      table(
        "环节 耗时 状态 Span 父级",
        x.trace.map((y) => [
          esc(y.layer),
          y.ms.toFixed(2) + " ms",
          "<span class=" + y.status + ">" + esc(y.note || y.status) + "</span>",esc(y.span_id||"—"),esc(y.parent_id||"—"),
        ]),
      ) +
      (x.retryable ? btn("重新执行", "retryJob('" + id + "')", "blue") : "") +
      (x.status === "queued" && x.u === data.u
        ? btn("取消任务", "cancelJob('" + id + "')")
        : "") +
      (x.reviews || [])
        .map(
          (y) =>
            "<p>" +
            esc(y.reviewer) +
            " · " +
            esc(y.verdict) +
            " " +
            esc(y.note) +
            "</p>",
        )
        .join("") +
      (admin && x.status === "done"
        ? "<input id=opinion placeholder=评审意见>" +
          btn("通过", "reviewJob('通过')") +
          btn("退回", "reviewJob('退回')")
        : "") +
      (x.status === "done" && ["模型", "AgentScope", "SOP"].includes(j.kind)
        ? btn("保存为 SOP", "extractSop()")
        : "") +
      (page === "代码沙箱" && j.kind === "模型" && x.status === "done"
        ? btn("载入编辑器", "loadCode()", "primary")
        : "") +
      "<details><summary>输入</summary><pre>" +
      esc(j.text) +
      "</pre></details>",
  );
  if (waiting) pollDetail(id, x.status, version, delay, message);
}
async function cancelJob(id) {
  if (active !== id) return;
  clearTimeout(timer);
  const version = ++detailVersion;
  $("#jobFeedback").textContent = "正在确认取消结果…";
  let message;
  try {
    await api("cancel", {id});
    message = "已取消排队";
  } catch (error) {
    message = error.status ? error.message : "取消结果未确认，请核对最新状态。";
  }
  if (version === detailVersion && modal.open) await detail(id, 850, message);
}
async function retryJob(id) {
  if (active !== id || submitting) return;
  if (!confirm("重新执行会创建新任务，可能再次消耗算力。请先确认上次执行结果。")) return;
  await submitJob({}, "job/" + id + "/retry");
}
async function metrics() {
  let r = await fetch("/metrics", {
    headers: { Authorization: "Bearer " + sessionStorage.token },
  });
  popup("<pre>" + esc(await r.text()) + "</pre>");
}
async function createSession() {
  let name = prompt("会话名称");
  if (!name) return;
  sid = (await api("session", { name })).id;
  await go(page);
}
function editCode(code) {
  const i = $("#lang").selectedIndex;
  $("#editor").innerHTML =
    '<textarea id=code hidden data-path="' +
    ["main.py", "main.js", "Main.java"][i] +
    '"></textarea>';
  $("#code").value =
    code ??
    [
      "print(sum(range(101)))",
      "console.log(6*7)",
      "class Main { public static void main(String[] args) { System.out.println(42); } }",
    ][i];
  $("#editor").insertAdjacentHTML(
    "beforeend",
    '<iframe title="AgentScope 代码编辑器" src="/editor/index.html"></iframe>',
  );
}
function formatResult(text){try{return JSON.stringify(JSON.parse(text),null,2)}catch{return text}}
function modeHelp(){
 const remote=val('kind')==='RSI'
 for (let key of ['roundLabel','hint','expected'])$('#'+key).hidden=remote
 $('#modeInfo').textContent=remote?'上框填写已登记 RSIOptimize 任务的 JSON 输入。仅提交预运行。':'前半样例训练，剩余样例只作最终验证。'
 $('#text').placeholder=remote?'按内网控制面要求填写 JSON 对象':'待优化指令'
}
async function checkRemote(){let result=await api('agentloop/'+active);if($('#remote'))$('#remote').textContent=JSON.stringify(result,null,2)}
async function adopt(){await api('candidate',{id:active});await go('智能体')}
const modelKinds = ["模型", "AgentScope", "SOP"];
function updateMode() {
  const kind = val("kind"), model = modelKinds.includes(kind);
  const single = model && $("#single").checked;
  $("#modelOptions").hidden = !model;
  $("#rememberLabel").hidden = single || kind === "SOP";
  if (!model || single || kind === "SOP") $("#remember").checked = false;
  const status = $("#modeStatus");
  status.textContent = model
    ? (data.models.length ? "已登记模型，运行后查看实际调用" : "未配置模型，可切换到本地检索")
    : ({
        "检索": "本地检索知识与记忆，无需模型",
        ReMe: "仅检索个人记忆，无需模型",
        MCP: data.services.includes("MCP") ? "已登记 MCP，请输入工具请求 JSON" : "未登记 MCP 服务",
      })[kind];
  $("#contextHint").textContent = (single
    ? "仅使用本次输入和所选技能，保留任务记录，不加入后续对话。"
    : "使用知识库、记忆和最近对话。") +
    (kind === "SOP" ? "每个非空行一步，最多 10 步。后续步骤会带入之前的结果。" : "") +
    ($("#cache").checked ? " 相同会话内，模型和完整输入一致且已报告用量时，结果可复用一小时。" : "");
}

async function run(nightly = false, kind = val("kind")) {
  if ($("#text")?.dataset.loading) return notify("智能体指令正在加载，请稍候");
  const text = val(kind === "代码" ? "code" : "text");
  if(kind==='RSI'){try{let x=JSON.parse(text);if(!x||Array.isArray(x)||typeof x!=='object')throw Error()}catch{return notify('请输入有效的 RSI 任务 JSON 对象')}}
  if (!text.trim()) return notify("请先输入内容");
  if (kind === "SOP" && text.split(/\r\n?|\n/).filter(line => line.trim()).length > 10)
    return notify("SOP 最多 10 个非空步骤，请拆分后再提交");
  const model = modelKinds.includes(kind);
  const single = model && !!$("#single")?.checked;
  if (model && !data.models.length) return notify("尚未登记内网模型，请联系管理员或选择检索");
  if (kind === "MCP" && !data.services.includes("MCP")) return notify("尚未登记 MCP 服务");
  return submitJob({
    sid,
    kind,
    context_mode: single ? "single" : "conversation",
    text,
    nightly,
    lang: val("lang"),
    deps: val("deps"),
    task: val("task") || "chat",
    complex: model && !!$("#complex")?.checked,
    cache: model && !!$("#cache")?.checked,
    skill: model ? val("skill") : "",
    expected: kind==='RSI'?'':val("expected"),
    method:val('method')||'exact_match',
    rounds:Number(val('rounds')||1),remember: model && !single && kind !== "SOP" && !!$("#remember")?.checked,
  });
}
async function savePolicy() {
  let b = { rev: data.rev, rsi: $("#rsi").checked };
  for (let k of Object.keys(data.options)) b[k] = val(k);
  await api("config", b);
  await go(page);
  notify("已更新，新建会话加载最新制品源");
}
async function member() {
  let name = prompt("用户名称，同名用户会重置令牌");
  if (!name) return;
  let x = await api("member", { name });
  await go(page);
  popup("<p>仅显示一次，请妥善保存</p><pre>" + esc(x.token) + "</pre>");
}
function newDoc() {
  popup(
    "<h2>新建" +
      page +
      '</h2><input id=name placeholder="名称"><textarea id=body placeholder="' +
      (page === "SOP" ? "最多 10 个非空步骤，每行一步，后续步骤自动引用前面结果" : "内容") +
      '"></textarea>' +
      btn("保存", "saveDoc()", "primary"),
  );
}
async function saveDoc() {
  await api("doc", { kind: page, name: val("name"), body: val("body") });
  await go(page);
}
async function draft() {
  let name = prompt("保存为新版本");
  if (name) {
    await api("doc", {
      kind: "代码草稿",
      name,
      body: JSON.stringify({
        lang: val("lang"),
        deps: val("deps"),
        code: val("code"),
      }),
    });
    notify("草稿已保存");
  }
}
async function loadDocs(cursors = []) {
  const target = $("#docList"), version = navigation;
  const before = cursors.at(-1) || "";
  target.textContent = "正在读取列表…";
  try {
    const result = await api("docs?kind=" + encodeURIComponent(page) + "&before=" + encodeURIComponent(before));
    if (version !== navigation || !target.isConnected) return;
    target.innerHTML = table("名称 内容 操作", result.items.map(x => [
      esc(x.name), esc(x.preview),
      btn("查看", "showDoc('" + x.id + "')") +
        btn("删除", "removeItem('docs','" + x.id + "')", "link"),
    ])) + '<div class=row>' +
      (before ? '<button id=prevDocs>上一页</button>' : "") +
      (result.before ? '<button id=nextDocs>下一页</button>' : "") + '</div>';
    if (before) $("#prevDocs").onclick = () => loadDocs(cursors.slice(0, -1));
    if (result.before) $("#nextDocs").onclick = () => loadDocs([...cursors, result.before]);
  } catch (error) {
    if (version !== navigation) return;
    target.innerHTML = '<p role=alert>列表读取失败 · ' + esc(error.message) + '</p>' +
      btn("刷新列表", "loadDocs()");
  }
}

async function showDoc(id) {
  const version = navigation;
  popup('<p id=docLoading>正在读取正文…</p>');
  const loading = $("#docLoading");
  try {
    const d = await api("docs/" + encodeURIComponent(id));
    if (version !== navigation || !modal.open || !loading.isConnected) return;
    popup("<h2>" + esc(d.name) + "</h2><pre>" + esc(d.body) +
      '</pre><button class=primary id=useDoc>打开使用</button>');
    $("#useDoc").onclick = () => useDoc(d);
  } catch (error) {
    if (version === navigation && modal.open && loading.isConnected)
      popup('<p role=alert>正文读取失败 · ' + esc(error.message) + '</p>' +
        btn("重新读取", "showDoc('" + id + "')"));
  }
}

async function useDoc(d) {
  if (page === "代码草稿") {
    let x = JSON.parse(d.body);
    await go("代码沙箱");
    $("#lang").value = x.lang;
    $("#deps").value = x.deps;
    editCode(x.code);
    return;
  }
  if (page === "评测集") {
    await go("评测");
    $("#expected").value = d.body;
    return;
  }
  await go("首页");
  $("#kind").value = d.kind === "SOP" ? "SOP" : "模型";
  updateMode();
  if (d.kind === "技能") $("#skill").value = d.name;
  else $("#text").value = d.body;
}
async function removeItem(kind, id) {
  if (confirm("确认移除此记录？")) {
    await api(kind, { id });
    go(page);
  }
}
async function applyPreset(id) {
  const target = $("#text"), previous = target.value, version = ++presetVersion;
  if (!id) {
    delete target.dataset.loading;
    target.value = "";
    return;
  }
  target.dataset.loading = "1";
  try {
    const doc = await api("docs/" + encodeURIComponent(id));
    if (!target.isConnected || version !== presetVersion) return;
    if (target.value !== previous) {
      $("#preset").value = "";
      return notify("已保留刚编辑的内容，请重新选择智能体");
    }
    target.value = doc.body;
  } catch (error) {
    if (target.isConnected && version === presetVersion) {
      $("#preset").value = "";
      notify("智能体读取失败 · " + error.message);
    }
  } finally {
    if (version === presetVersion) delete target.dataset.loading;
  }
}
async function saveAgent() {
  let name = prompt("智能体名称");
  if (name && val("text")) {
    await api("doc", { kind: "智能体", name, body: val("text") });
    await go("Harness");
  }
}
async function invokeTool() {
  if (!val("tool")) return notify("请先登记 MCP 工具");
  return submitJob({
    sid,
    kind: "MCP",
    text: JSON.stringify({
      name: val("tool"),
      arguments: JSON.parse(val("args")),
    }),
  });
}
async function writeCode() {
  if (!data.models.length) return notify("尚未登记内网模型，可直接编辑和保存草稿");
  let text = prompt("请描述要编写的程序");
  if (!text) return;
  return submitJob({
    sid,
    kind: "模型",
    task: "code",
    text:
      "仅返回可直接运行的 " +
      val("lang") +
      " 源代码，不含 Markdown。需求：" +
      text,
  });
}
async function loadCode() {
  let row = await api("job/" + active);
  modal.close();
  editCode(
    row.output
      .trim()
      .replace(/^```[^\n]*\n/, "")
      .replace(/\n```$/, ""),
  );
}
function downloadCode() {
  let a = document.createElement("a");
  a.download = $("#code").dataset.path;
  a.href = URL.createObjectURL(new Blob([val("code")], { type: "text/plain" }));
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 500);
}
async function extractSop() {
  let row = await api("job/" + active);
  let name = prompt("SOP 名称");
  if (!name) return;
  let item = JSON.parse(row.body);
  await api("doc", {
    kind: "SOP",
    name,
    body: item.kind === "SOP" ? item.text : item.text.replace(/\s+/g, " "),
  });
  await go("SOP");
}
async function reviewJob(verdict) {
  let id = active;
  await api("review", { id, verdict, note: val("opinion") });
  await detail(id);
}
async function routes() {
  await api("routing", {
    rev: data.rev,
    enabled: Array.from(
      document.querySelectorAll(".route:checked"),
      (e) => e.value,
    ),
  });
  await go(page);
  notify("已保存");
}
function estimate(rate) {
  $("#amount").textContent =
    "折算费用约 " +
    ((Math.max(0, Number(rate)) * data.totals.used) / 1000000).toFixed(4) +
    " 元";
}
if (sessionStorage.token)
  go(location.pathname === "/admin" ? "租户总览" : "首页");
else login();

async function showSandboxes() {
  const rows = await api("sandboxes");
  const states = {idle:"空闲", paused:"已暂停", running:"执行中", purge:"等待回收"};
  popup("<h2>AgentScope 工作区</h2>" +
    "<p>这里只显示平台记录。空闲后自动暂停，保留期结束后回收。集群可能提前释放临时文件。</p>" +
    btn("刷新", "showSandboxes()", "link") +
    table("会话 用户 语言 状态 最近使用 计划回收 操作", rows.filter(x=>admin || x.u===data.u).map(x=>[
      esc(x.name || x.sid.slice(0,8)) + " · " + esc(x.wid.slice(0,8)), esc(x.u), esc(x.lang),
      esc(states[x.state]) + (x.retries ? " · 重试 " + esc(x.retries) : ""),
      date(x.last_use), x.state==="purge" ? "尽快" : date(x.expires),
      ["idle","paused"].includes(x.state) ?
        btn("释放", "releaseSandbox('" + x.wid + "')", "link") : "—"
    ])));
}
async function releaseSandbox(wid) {
  if (!confirm("释放工作区将永久删除其中的临时文件和依赖。确认继续？")) return;
  await api("sandboxes/release", {wid});
  await showSandboxes();
}
