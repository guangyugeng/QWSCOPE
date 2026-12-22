// One offline UI for the directory, account switcher and tenant administration.
const enterprise = (() => {
  const $ = (s) => document.querySelector(s),
    main = $("main"),
    dialog = $("dialog");
  const platform = location.pathname === "/platform",
    account = location.pathname === "/account";
  const area = platform ? "platform" : "account",
    vault = sessionStorage;
  const e = (x) =>
    String(x ?? "").replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
  const num = (x) => Number(x || 0).toLocaleString("zh-CN");
  const states = {
    active: "运行中",
    paused: "已停用",
    deleted: "已删除",
    accepted: "已接受",
    pending: "待审批",
    rejected: "已拒绝",
    revoked: "已撤销",
  };
  const actions = {
    pause: "停用",
    resume: "启用",
    delete: "删除",
    restore: "恢复",
    edit: "资源配置",
    owner: "管理员",
    retire: "撤销管理员",
    switch: "进入",
    unlink: "解绑",
    accept: "接受",
    reject: "拒绝",
    revoke: "撤销",
    run: "运行",
    enable: "启用",
    disable: "停用",
    reset: "重签",
    assign: "分配",
    rotate: "重签账号令牌",
  };
  const rights = {
    model: "模型调用",
    sandbox: "代码沙箱",
    tool: "MCP 工具",
    knowledge: "知识与记忆",
    design: "智能体开发",
    evaluate: "评测",
    schedule: "定时任务",
    shared: "共享智能体",
    files: "文件空间",
  };
  const badge = (x) => `<span class="pill ${e(x)}">${e(states[x] || x)}</span>`;
  const button = (op, title, cls = "", i = "") =>
    `<button type="button" class="${cls}" data-op="${op}" data-index="${i}">${e(title || actions[op] || op)}</button>`;
  const field = (title, name, v = "", opts = "required") =>
    `<label>${e(title)}<input autocomplete="off" name="${name}" value="${e(v)}" ${opts}></label>`;
  const select = (title, name, list, v = "", empty = "") =>
    `<label>${title}<select name="${name}">${empty ? `<option value="">${empty}</option>` : ""}${list.map((x) => `<option ${x === v ? "selected" : ""}>${e(x)}</option>`).join("")}</select></label>`;
  const choice = (title, k, v, on) =>
    `<label><input type="checkbox" name="${k}" value="${e(v)}" ${on ? "checked" : ""}>${e(title)}</label>`;
  const panel = (title, body) =>
    `<section class="surface"><h2>${title}</h2>${body}</section>`;
  const grid = (obj) =>
    '<div class="tiles">' +
    Object.entries(obj)
      .map(([k, v]) => `<div><small>${k}</small><b>${e(v)}</b></div>`)
      .join("") +
    "</div>";
  const table = (labels, items) =>
    items.length
      ? `<div class="scroll"><table><thead><tr>${labels
          .split(" ")
          .map((x) => "<th>" + x + "</th>")
          .join(
            "",
          )}</tr></thead><tbody>${items.map((r) => "<tr>" + r.map((x) => "<td>" + x + "</td>").join("") + "</tr>").join("")}</tbody></table></div>`
      : "<p>暂无记录</p>";
  const head = (title, note, extra = "") =>
    `<div class="strip"><div><h1>${title}</h1><p>${note}</p></div><div class="push">${extra}</div></div>`;
  let state,
    view = "list",
    filter = "",
    query = "",
    refreshTimer,
    feedbackTimer;
  function feedback(msg) {
    if (dialog.open && dialog.querySelector("[role=alert]")) {
      dialog.querySelector("[role=alert]").textContent = msg;
      return;
    }
    if (!platform && !account) return notify(msg);
    const box = $("#feedback");
    box.hidden = false;
    box.textContent = msg;
    clearTimeout(feedbackTimer);
    feedbackTimer = setTimeout(() => (box.hidden = true), 4200);
  }
  async function call(path, body, token = vault[area]) {
    const r = await fetch("/api/" + path, {
      method: body ? "POST" : "GET",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + (token || ""),
      },
      body: JSON.stringify(body),
    });
    const x = await r.json();
    if (!r.ok) {
      if (r.status === 401 && token === vault[area]) {
        delete vault[area];
        loginForm();
      }
      throw Error(
        typeof x.detail === "string"
          ? x.detail
          : "参数无效，请检查名称、数字范围及必填项",
      );
    }
    return x;
  }
  function form(title, body, submit, fn) {
    dialog.classList.add("mt");
    dialog.innerHTML = `<form><h2>${e(title)}</h2>${body}<div role="alert"></div><div class="strip"><span class="push"></span>${button("close", "取消")}<button class="mainbtn">${submit}</button></div></form>`;
    dialog.querySelector("form").onsubmit = async (ev) => {
      ev.preventDefault();
      const f = ev.target,
        ok = f.querySelector(".mainbtn");
      ok.disabled = true;
      try {
        const fd = new FormData(f);
        await fn(Object.fromEntries(fd), fd);
        if (dialog.contains(f)) dialog.close();
      } catch (err) {
        feedback(err.message);
      } finally {
        ok.disabled = false;
      }
    };
    if (!dialog.open) dialog.showModal();
  }
  function secret(value, heading = "请保存访问令牌") {
    dialog.classList.add("mt");
    dialog.innerHTML = `<h2>${heading}</h2><p>仅显示一次，请通过受控渠道保存和交付。重签后旧令牌失效。</p><pre class="secret">${e(value)}</pre>${button("close", "已保存", "mainbtn")}`;
    if (!dialog.open) dialog.showModal();
  }
  function loginForm() {
    clearInterval(refreshTimer);
    dialog.close();
    $("#actions").innerHTML = "";
    main.innerHTML = `<form class="surface loginbox"><h1>${platform ? "平台运营中心" : "切换租户"}</h1><p>${platform ? "管理租户生命周期、资源配额与全局运营。" : "一个账号关联多个租户，各工作空间独立授权。"}</p>${field(platform ? "平台超级管理员令牌" : "多租户账号令牌", "access", "", "type=password required")}<button class="mainbtn">进入</button><div role="alert"></div><a href="/user">返回工作台</a> · <a href="/admin">租户管理</a></form>`;
    main.querySelector("form").onsubmit = (ev) => {
      ev.preventDefault();
      vault[area] = ev.target.elements.access.value.trim();
      refresh().catch((err) => feedback(err.message));
    };
  }
  function progress(used, cap) {
    if (!cap) return num(used) + "<small>未设上限</small>";
    return `<b>${num(used)}</b> / ${num(cap)}<progress class="${used >= cap * 0.8 ? "limit" : ""}" value="${Math.min(used, cap)}" max="${cap}"></progress>`;
  }
  function renderRows() {
    const items = state.tenants
      .map((r, i) => ({ ...r, i }))
      .filter(
        (r) =>
          (!filter || filter === r.state) &&
          (r.t + " " + r.label).toLowerCase().includes(query.toLowerCase()),
      );
    $("#directory").innerHTML = table(
      "租户 状态 成员 今日Token与预留 任务并发 沙箱占用 文档MiB 操作",
      items.map((r) => {
        const ops = {
          active: ["edit", "owner", "pause"],
          paused: ["edit", "resume", "delete"],
          deleted: ["restore"],
        }[r.state];
        return [
          `<b>${e(r.label)}</b><small>${e(r.t)} · ${r.independent ? "独立库" : "共享库"}</small>`,
          r.unavailable ? "存储或配置异常" : badge(r.state),
          num(r.members) + " / " + (r.limits.seats || "∞"),
          progress((r.today || 0) + (r.pending || 0), r.limits.daily),
          num(r.running) +
            " / " +
            r.limits.workers +
            "<small>排队 " +
            num(r.queued) +
            "</small>",
          num(r.boxes) +
            " / " +
            r.limits.slots +
            "<small>" +
            (r.sandbox ? "服务已登记" : "未登记服务") +
            "</small>",
          ((r.bytes || 0) / 1048576).toFixed(2) +
            " / " +
            (r.limits.storage || "∞"),
          ops
            .map((op) =>
              button(
                op,
                "",
                ["delete", "pause"].includes(op) ? "danger" : "",
                r.i,
              ),
            )
            .join(""),
        ];
      }),
    );
  }
  function platformPage() {
    const live = state.tenants.filter((r) => r.state === "active"),
      sum = (k) => live.reduce((a, r) => a + (r[k] || 0), 0);
    $("#actions").innerHTML =
      e(state.actor) +
      "　" +
      button("refresh", "刷新") +
      button("logout", "退出");
    const alarms = live.filter(
      (r) =>
        r.unavailable ||
        (r.limits.daily && r.today + r.pending >= r.limits.daily * 0.8) ||
        (r.limits.lifetime && r.tokens + r.held >= r.limits.lifetime * 0.8),
    );
    main.innerHTML =
      head(
        "平台运营中心",
        "每 30 秒刷新 · 指标汇总运行中租户，按北京时间统计",
        button("new", "＋ 创建租户", "mainbtn"),
      ) +
      grid({
        "运行租户 / 全部": live.length + " / " + state.tenants.length,
        成员席位: num(sum("members")),
        "今日 Token": num(sum("today")),
        "运行 / 排队": sum("running") + " / " + sum("queued"),
        累计失败任务: num(sum("errors")),
      }) +
      (alarms.length
        ? '<div class="surface alert">预算使用 ≥ 80% 或服务配置异常　' +
          alarms.map((x) => e(x.label)).join("、") +
          "</div>"
        : "") +
      '<div class="tabline">' +
      [
        ["list", "租户管理"],
        ["monitor", "资源监控"],
        ["audit", "平台审计"],
      ]
        .map(([k, v]) => button(k, v, view === k ? "chosen" : ""))
        .join("") +
      "</div>" +
      (view === "audit"
        ? panel(
            "最近 150 条操作",
            table(
              "时间 操作人 动作 租户 详情",
              state.audit.map((r) => [
                new Date(r.at * 1000).toLocaleString("zh-CN"),
                e(r.actor),
                e(actions[r.action] || r.action),
                e(r.t),
                '<div style="white-space:normal;overflow-wrap:anywhere;max-width:480px">' +
                  e(r.detail) +
                  "</div>",
              ]),
            ),
          )
        : view === "monitor"
          ? panel(
              "运行中租户 · 资源使用情况",
              table(
                "租户 累计Token与占额 今日实测 今日预留 总任务 失败任务 沙箱单实例",
                live
                  .sort((a, b) => b.tokens - a.tokens)
                  .map((r) => [
                    e(r.t),
                    progress(r.tokens + r.held, r.limits.lifetime),
                    num(r.today),
                    num(r.pending),
                    num(r.jobs),
                    num(r.errors),
                    r.limits.cpu + " CPU · " + r.limits.memory + " GiB",
                  ]),
              ),
            )
          : '<section class="surface"><div class="strip"><input id="searchTenant" placeholder="搜索名称或标识" value="' +
            e(query) +
            '"><select id="filterState"><option value="">全部状态</option>' +
            ["active", "paused", "deleted"]
              .map(
                (x) =>
                  `<option value="${x}" ${filter === x ? "selected" : ""}>${states[x]}</option>`,
              )
              .join("") +
            '</select></div><div id="directory"></div></section>');
    if (view === "list") {
      renderRows();
      $("#filterState").onchange = (ev) => {
        filter = ev.target.value;
        renderRows();
      };
      $("#searchTenant").oninput = (ev) => {
        query = ev.target.value;
        renderRows();
      };
    }
  }
  const specs = {
    daily: ["每日 Token", 0, 1e13, 0],
    lifetime: ["累计 Token", 0, 1e15, 0],
    seats: ["成员席位", 0, 1e6, 0],
    storage: ["文档容量 MiB", 0, 1e6, 0],
    workers: ["任务并发", 1, 30, 30],
    slots: ["沙箱并发", 0, 30, 3],
    cpu: ["每箱 CPU 核", 1, 16, 1],
    memory: ["每箱内存 GiB", 1, 64, 1],
  };
  function resources(r) {
    const q = r?.limits || {};
    return (
      '<div class="fields">' +
      Object.entries(specs)
        .map(([k, [title, min, max, initial]]) =>
          field(
            title,
            k,
            q[k] ?? initial,
            `type=number min="${min}" max="${max}" required`,
          ),
        )
        .join("") +
      "</div><p>预算、席位、容量填 0 表示不限。沙箱并发填 0 表示关闭。平台上限与租户限制同时生效。</p>" +
      (r
        ? select("沙箱资源池", "pool", r.pools || [], q.pool, "默认沙箱")
        : "") +
      choice("允许跨租户共享指令快照", "sharing", "1", q.sharing) +
      (r
        ? choice("允许全部已登记模型", "all", "1", q.models === null) +
          '<div class="checks">' +
          (r.catalog || [])
            .map((m) => choice(m, "models", m, q.models?.includes(m)))
            .join("") +
          "</div><p>取消全选后，仅放行勾选的模型。未选模型时全部阻止。</p>"
        : "")
    );
  }
  async function directoryAction(op, i) {
    if (["list", "monitor", "audit"].includes(op)) {
      view = op;
      platformPage();
      return;
    }
    const r = state.tenants[i],
      t = r?.t,
      create = op === "new";
    let body = "";
    if (create || op === "edit")
      body =
        (create
          ? field("租户标识", "tenant") + field("首位租户管理员", "owner")
          : "") +
        field("显示名称", "label", r?.label, "maxlength=80") +
        resources(r);
    else if (op === "owner")
      body =
        "<p>当前管理员　" +
        e((r.admins || []).join("、")) +
        "</p>" +
        field("管理员名称", "owner") +
        choice("撤销该管理员权限并停用账号", "retire", "yes", false) +
        field("输入租户标识确认", "confirm");
    else if (op === "delete")
      body =
        "<p>软删除将撤销令牌、账号绑定及共享。保留业务数据，恢复后须重新签发令牌。</p>" +
        field("输入租户标识确认", "confirm");
    else
      body =
        "<p>" +
        ({
          pause: "停用将取消排队任务并暂停访问，在途调用可能继续完成。",
          resume: "重新允许该租户访问。",
          restore: "恢复后仍处于停用状态，请启用并重签令牌。",
        }[op] || "") +
        "</p>";
    form(
      create ? "创建独立租户" : actions[op] + " · " + t,
      body,
      create ? "创建" : "确认",
      async (b, f) => {
        let payload = create
          ? { tenant: b.tenant, owner: b.owner }
          : {
              tenant: t,
              action: op === "owner" && b.retire ? "retire" : op,
              rev: r.rev,
              confirm: b.confirm || "",
              owner: b.owner || "",
            };
        if (create || op === "edit") {
          payload.label = b.label;
          payload.limits = {
            ...Object.fromEntries(
              Object.keys(specs).map((k) => [k, Number(b[k])]),
            ),
            sharing: !!b.sharing,
            pool: b.pool || "",
            models: create || b.all ? null : f.getAll("models"),
          };
        }
        const out = await call(
          "platform/" + (create ? "create" : "change"),
          payload,
        );
        if (out.token)
          secret(out.token, "租户管理员令牌 · " + e(out.tenant || t));
        await refresh();
      },
    );
  }
  function accountPage() {
    $("#actions").innerHTML = button("rotate") + button("logout", "退出");
    main.innerHTML =
      head(
        "我的租户",
        "切换后会重新载入该租户的权限、会话和工作区。",
        button("add", "＋ 关联租户", "mainbtn"),
      ) +
      panel(
        "已绑定的成员身份",
        table(
          "租户 成员 状态 操作",
          state.map((r, i) => [
            e(r.label) + "<small>" + e(r.t) + "</small>",
            e(r.u),
            badge(r.state),
            (r.state === "active" && r.enabled
              ? button("switch", "", "mainbtn", i)
              : "") + button("unlink", "", "danger", i),
          ]),
        ),
      );
  }
  async function accountAction(op, i) {
    const tenant = state[i]?.t || "";
    if (op === "switch") {
      const x = await call("account/change", { action: op, tenant });
      vault.token = x.token;
      location.href = "/user";
      return;
    }
    form(
      op === "add" ? "关联租户" : actions[op] + " " + tenant,
      op === "add"
        ? field("目标租户的成员令牌", "token", "", "type=password required")
        : "<p>确认后相关的切换会话会失效。</p>",
      "确认",
      async (b) => {
        const x = await call("account/change", { action: op, tenant, ...b });
        if (x.account) {
          vault.account = x.account;
          secret(x.account, "请保存新的账号令牌");
        }
        await refresh();
      },
    );
  }
  function orgPage() {
    const { stats: z, limits: q, members, roles, departments } = state;
    main.innerHTML =
      '<div class="mt">' +
      head(
        "组织与权限",
        e(data.label) +
          " · " +
          (state.independent ? "独立数据库" : "共享数据库"),
        button("member", "＋ 新增成员", "mainbtn"),
      ) +
      grid({
        "成员 / 席位": z.members + " / " + (q.seats || "∞"),
        "今日 Token / 预算":
          num(z.today) + " / " + (q.daily ? num(q.daily) : "∞"),
        "文档 MiB": (z.bytes / 1048576).toFixed(2) + " / " + (q.storage || "∞"),
        沙箱占用: z.boxes + " / " + q.slots,
      }) +
      panel(
        "成员",
        table(
          "姓名 部门 角色 状态 操作",
          members.map((m, i) => [
            e(m.u),
            e(m.dept || "—"),
            m.admin ? "租户管理员" : e(m.role || "默认成员"),
            badge(m.enabled ? "active" : "paused"),
            m.admin
              ? "平台管理"
              : button("assign", "", "", i) +
                button("reset", "", "", i) +
                button(m.enabled ? "disable" : "enable", "", "", i),
          ]),
        ),
      ) +
      '<div class="split">' +
      panel(
        "部门 " + button("department", "＋ 新建"),
        table(
          "名称 上级 操作",
          departments.map((d, i) => [
            e(d.name),
            e(d.parent || "—"),
            button("department", "调整", "", i) +
              button("remove_department", "删除", "", i),
          ]),
        ),
      ) +
      panel(
        "自定义角色 " + button("role", "＋ 新建"),
        "<p>默认成员可使用全部个人功能。自定义角色只授予勾选的操作。模型任务会读取知识与记忆，需同时授权。</p>" +
          table(
            "角色 授权项 操作",
            roles.map((r, i) => [
              e(r.name),
              e(r.grants.map((x) => rights[x]).join("、") || "无"),
              button("role", "编辑", "", i) +
                button("remove_role", "删除", "", i),
            ]),
          ),
      ) +
      "</div></div>";
  }
  async function orgAction(op, i) {
    const { members, roles, departments } = state;
    const item = op.includes("role")
      ? roles[i]
      : op.includes("department")
        ? departments[i]
        : members[i];
    const name = item?.name || item?.u || "";
    let body = field(
      "名称",
      "name",
      name,
      name ? "readonly" : "required maxlength=40",
    );
    if (op === "department")
      body += select(
        "上级部门",
        "parent",
        departments.map((x) => x.name).filter((x) => x !== name),
        item?.parent,
        "顶级部门",
      );
    if (op === "role")
      body +=
        '<div class="checks">' +
        Object.entries(rights)
          .map(([k, v]) => choice(v, "grants", k, item?.grants.includes(k)))
          .join("") +
        "</div>";
    if (op === "assign")
      body +=
        select(
          "部门",
          "dept",
          departments.map((x) => x.name),
          item.dept,
          "未分配",
        ) +
        select(
          "角色",
          "role",
          roles.map((x) => x.name),
          item.role,
          "默认成员",
        );
    if (["disable", "reset", "enable"].includes(op))
      body += "<p>操作将撤销原令牌及多租户绑定。启用或重签后请保存新令牌。</p>";
    form(
      actions[op] ||
        { member: "新增成员", role: "角色权限", department: "部门层级" }[op] ||
        "删除",
      body,
      "确认",
      async (b, f) => {
        if (op === "role") b.grants = f.getAll("grants");
        if (op === "member" && members.some((x) => x.u === b.name.trim()))
          throw Error("成员已存在，请使用重签");
        const x = await api(
          op === "member" ? "member" : "org/change",
          op === "member" ? b : { action: op, ...b },
        );
        if (x.token) secret(x.token);
        await render("组织与权限");
      },
    );
  }
  function sharePage() {
    main.innerHTML =
      '<div class="mt">' +
      head(
        "共享智能体",
        "只共享指令快照，使用接收方自己的模型、会话及预算。",
        admin && state.enabled ? button("offer", "＋ 发起共享", "mainbtn") : "",
      ) +
      (!state.enabled
        ? panel(
            "当前租户未开放共享",
            "<p>双方均需由平台管理员开启跨租户共享。</p>",
          )
        : "") +
      panel(
        "收到的授权",
        table(
          "智能体 来自 状态 操作",
          state.incoming.map((r, i) => [
            e(r.name),
            e(r.src),
            badge(r.state),
            r.state === "pending"
              ? button("accept", "", "", i) + button("reject", "", "", i)
              : button("run", "", "mainbtn", i),
          ]),
        ),
      ) +
      (admin
        ? panel(
            "发出的授权",
            table(
              "智能体 目标租户 状态 操作",
              state.outgoing.map((r, i) => [
                e(r.name),
                e(r.dest),
                badge(r.state),
                ["pending", "accepted"].includes(r.state)
                  ? button("revoke", "", "danger", i)
                  : "—",
              ]),
            ),
          )
        : "") +
      "</div>";
  }
  function shareAction(op, i) {
    const r = (op === "revoke" ? state.outgoing : state.incoming)[i];
    const docs = data.docs.filter((x) => x.kind === "智能体");
    if (op === "offer" && !docs.length)
      return feedback("请先在智能体页面创建指令模板");
    let body =
      op === "offer"
        ? '<label>智能体<select name="id">' +
          docs
            .map((x) => `<option value="${e(x.id)}">${e(x.name)}</option>`)
            .join("") +
          "</select></label>" +
          field("接收方租户标识", "target") +
          "<p>接收方可以查看并保留指令内容。撤销仅阻止未来运行，请确认指令允许外发。</p>"
        : op === "run"
          ? '<label>运行会话<select name="sid">' +
            data.sessions
              .map((x) => `<option value="${e(x.id)}">${e(x.name)}</option>`)
              .join("") +
            '</select></label><label>补充指令<textarea name="text" maxlength="6000"></textarea></label>'
          : "<p>" + e(r?.name) + "</p>";
    form(actions[op] || "发起共享", body, "确认", async (b) => {
      await api("shares/change", { action: op, id: r?.id, ...b });
      if (op === "run") await go("我的任务");
      else await render("共享智能体");
    });
  }
  function filePage() {
    main.innerHTML =
      '<div class="mt">' +
      head(
        "文件空间",
        "当前租户内仅本人可访问 · 单文件最大 16 MiB · 与文档共用租户容量",
        button("upload", "＋ 上传文件", "mainbtn"),
      ) +
      panel(
        "我的文件",
        table(
          "文件名 大小 上传时间 操作",
          state.map((r, i) => [
            e(r.name),
            num(r.size) + " B",
            new Date(r.stamp * 1000).toLocaleString("zh-CN"),
            button("download", "下载", "", i) +
              button("remove", "删除", "danger", i),
          ]),
        ),
      ) +
      "</div>";
  }
  async function fileAction(op, i) {
    const item = state[i];
    const req = async (path, init = {}) => {
      const r = await fetch("/api/files/" + path, {
        ...init,
        headers: { Authorization: "Bearer " + vault.token },
      });
      if (!r.ok) throw Error((await r.json()).detail || "文件操作失败");
      return r;
    };
    if (op === "download") {
      const r = await req("download/" + item.id);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob());
      a.download = item.name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      return;
    }
    const upload = op === "upload";
    form(
      upload ? "上传文件" : "删除文件",
      upload
        ? '<label>文件<input name="file" required type="file"></label>'
        : "<p>" + e(item.name) + " · 删除后无法恢复</p>",
      "确认",
      async (b, f) => {
        if (upload) {
          const file = f.get("file");
          if (file.size > 16 * 1048576) throw Error("单文件上限 16 MiB");
          await req("upload?name=" + encodeURIComponent(file.name), {
            method: "POST",
            body: file,
          });
        } else await api("files/remove/" + item.id, {});
        await render("文件空间");
      },
    );
  }
  async function render(name) {
    if (name === "文件空间") {
      const files = await api("files/list");
      if (page === name) {
        state = files;
        filePage();
      }
      return;
    }
    const org = name === "组织与权限",
      res = await api(org ? "org/state" : "shares/state");
    if (page !== name) return;
    state = res;
    org ? orgPage() : sharePage();
  }
  async function refresh() {
    if (!vault[area]) return loginForm();
    state = await call(platform ? "platform/overview" : "account/list");
    if (platform) platformPage();
    else accountPage();
    clearInterval(refreshTimer);
    if (platform)
      refreshTimer = setInterval(() => {
        if (
          !dialog.open &&
          !document.hidden &&
          !main.contains(document.activeElement)
        )
          refresh().catch((err) => feedback(err.message));
      }, 30000);
  }
  async function handle(event) {
    const el = event.target.closest("[data-op]");
    if (!el || !el.closest(".mt,#actions")) return;
    const { op, index } = el.dataset;
    if (op === "close") {
      dialog.close();
      return;
    }
    if (op === "logout") {
      vault.clear();
      loginForm();
      return;
    }
    if (op === "refresh") {
      await refresh();
      return;
    }
    if (op === "bind") {
      const x = await call("account/create", {}, vault.token);
      vault.account = x.account;
      secret(x.account, "请保存多租户账号令牌");
      return;
    }
    if (platform) return directoryAction(op, index);
    if (account) return accountAction(op, index);
    if (page === "文件空间") return fileAction(op, index);
    if (page === "组织与权限") return orgAction(op, index);
    if (page === "共享智能体") return shareAction(op, index);
  }
  function switcher() {
    dialog.classList.add("mt");
    dialog.innerHTML =
      '<h2>切换租户</h2><p>首次使用时，可用本租户原始令牌创建多租户账号。绑定其他租户需分别验证成员令牌。</p><div class="strip"><a href="/account">进入账号与租户列表 →</a>' +
      (!vault.account ? button("bind", "创建账号") : "") +
      button("close", "关闭") +
      "</div>";
    if (!dialog.open) dialog.showModal();
  }
  document.addEventListener("click", (ev) =>
    handle(ev).catch((err) => feedback(err.message)),
  );
  if (platform || account) {
    $("#scope").textContent = platform ? "超级管理员" : "多租户账号";
    document.title = "AgentOps · " + $("#scope").textContent;
    refresh().catch((err) => feedback(err.message));
  }
  return { render, switcher };
})();
