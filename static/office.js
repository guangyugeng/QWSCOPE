// Native browser controls and authenticated blob requests. No external viewer.
const Office = (() => {
  const formats = {
    docx: [
      "Word",
      "W",
      "#2864ce",
      "会议纪要",
      "首行为标题，使用「## 」开始小节。",
      "项目例会纪要\n## 已确认事项\n本周五评审新版方案。\n## 待办事项\n小陈于周三前汇总意见。\n小李更新文档，截止时间待确认。",
    ],
    xlsx: [
      "Excel",
      "X",
      "#138161",
      "任务台账",
      "从表格复制粘贴，Tab 分列，换行分行。输入 = 可写本地公式。",
      "事项\t负责人\t截止时间\t进度\n汇总意见\t小陈\t周三\t进行中\n更新文档\t小李\t待确认\t待开始",
    ],
    pptx: [
      "PowerPoint",
      "P",
      "#cd5632",
      "工作汇报",
      "每页首行为标题，单独一行 --- 开始下一页。",
      "本周工作汇报\n项目组 · 周例会\n---\n本周进展\n已完成方案初稿\n已汇总反馈意见\n---\n下周计划\n更新评审文档\n组织复盘",
    ],
    pdf: [
      "PDF",
      "PDF",
      "#ca3e51",
      "正式通知",
      "首行为标题，单独一行 --- 强制分页。",
      "方案评审通知\n\n请各组于周五参加新版方案评审会。\n会议地点待确认。\n\n请提前准备评审材料。",
    ],
  };
  let epoch = 0,
    url = "",
    dirty = false;
  const field = (key) => document.querySelector("#of-" + key);
  const icon = (f) =>
    '<span class="of-icon ' +
    f +
    '" style="--tone:' +
    formats[f][2] +
    '"><svg width="38" height="44" viewBox="0 0 38 44" aria-hidden="true"><path d="M9 2h16l10 10v27q0 3-3 3H9q-3 0-3-3V5q0-3 3-3Z" fill="currentColor" opacity=".13"/><path d="M25 2v10h10" fill="currentColor" opacity=".4"/><rect x="0" y="15" width="31" height="20" rx="4" fill="currentColor"/><text x="15.5" y="29" text-anchor="middle" fill="white" font-size="' +
    (f === "pdf" ? 10 : 14) +
    '" font-weight="700">' +
    formats[f][1] +
    "</text></svg></span>";
  const button = (key, label, css = "") =>
    '<button id="of-' + key + '" class="' + css + '">' + label + "</button>";
  function release() {
    if (url) URL.revokeObjectURL(url);
    url = "";
  }
  function leave(ask = false) {
    if (ask && dirty && !confirm("编辑尚未保存，确定离开？")) return false;
    dirty = false;
    epoch++;
    release();
    return true;
  }
  function mount(content) {
    release();
    dirty = false;
    epoch++;
    main.innerHTML = '<div class="of" id="of-root">' + content + "</div>";
    main.scrollTop = 0;
    return epoch;
  }
  async function blob(path, options = {}) {
    const r = await fetch("/api/office/" + path, {
      ...options,
      headers: { Authorization: "Bearer " + sessionStorage.token },
    });
    if (r.status === 401) login();
    if (!r.ok) throw Error((await r.json()).detail || "文件操作失败");
    return r;
  }
  async function download(id, rev, name, asPdf = false) {
    const r = await blob(id + "/download?rev=" + rev + "&pdf=" + asPdf);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = asPdf ? name.replace(/\.[^.]+$/, ".pdf") : name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 20000);
  }
  function run(key, fn) {
    const el = field(key);
    el.onclick = async () => {
      const label = el.innerHTML;
      el.disabled = true;
      el.textContent = "处理中…";
      try {
        await fn();
      } catch (e) {
        notify(e.message);
      } finally {
        el.disabled = false;
        el.innerHTML = label;
      }
    };
  }
  function back(key, fn) {
    field(key).onclick = () => {
      if (leave(true)) fn();
    };
  }
  function size(n) {
    return n >= 1048576
      ? (n / 1048576).toFixed(1) + " MB"
      : Math.ceil(n / 1024) + " KB";
  }
  async function start() {
    const v = mount("<h1>办公文档</h1><p>正在读取文档…</p>");
    const { files = [], isolation, runtime } = await api("office/list");
    if (v !== epoch) return;
    const id =
      mount(`<div class="of-head"><div><div class="of-eyebrow">日常办公智能体　/　文档沙箱</div><h1>办公文档</h1></div><span class="of-local">●　内网处理 · ${isolation === "opensandbox" ? "AgentScope 工作区" : isolation === "bwrap" ? "命名空间隔离" : "独立进程"}</span></div>
    ${runtime ? (runtime.installed ? `<details class="of-components"><summary>应用内办公组件</summary><small>LibreOffice ${esc(runtime.libreoffice)}　·　${esc(runtime.fonts.join(" / "))}　·　Tesseract ${esc(runtime.tesseract)}（${esc(runtime.languages.join("、"))}）</small></details>` : '<p class="error">未安装应用级办公组件，请联系管理员运行安装脚本。</p>') : ""}
    <div class="of-drop" id="of-drop"><div class="of-up"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/></svg></div><div class="grow"><b>拖放文件到这里</b><small>DOCX、XLSX、PPTX、PDF　·　单个文件不超过 20 MiB</small></div><input type="file" accept=".docx,.xlsx,.pptx,.pdf" hidden id="of-file" multiple>${button("upload", "上传文件", "blue")}</div>
    <div id="of-message" role="status"></div><h2>新建文档</h2><div class="of-grid">${Object.entries(
      formats,
    )
      .map(
        ([f, x]) =>
          '<button id="of-new-' +
          f +
          '">' +
          icon(f) +
          "<span><b>" +
          x[0] +
          "</b><small>" +
          x[3] +
          '</small></span><span class="of-plus">＋</span></button>',
      )
      .join("")}</div>
    <div class="of-head of-section"><h2>我的文档 <small>${files.length}</small></h2><input type="search" id="of-search" placeholder="搜索文件名" aria-label="搜索文件名"></div>
    <div id="of-rows"></div>`);
    for (const f of Object.keys(formats))
      field("new-" + f).onclick = () => create(f);
    let uploading = false;
    async function upload(list) {
      if (!list.length || uploading) return;
      uploading = true;
      field("upload").disabled = true;
      let last,
        errors = [];
      for (const f of list) {
        if (epoch !== id) return;
        field("message").textContent = "正在解析 " + f.name + "…";
        try {
          if (f.size > 20971520) throw Error("文件超过 20 MiB");
          const r = await blob("upload?name=" + encodeURIComponent(f.name), {
            method: "POST",
            body: f,
          });
          last = await r.json();
        } catch (e) {
          errors.push(f.name + " · " + e.message);
        }
      }
      if (epoch !== id) return;
      if (last && list.length === 1) return open(last.id);
      await start();
      if (field("message"))
        field("message").textContent = errors.length
          ? errors.join("　")
          : "已导入 " + list.length + " 个文件";
    }
    field("upload").onclick = () => field("file").click();
    field("file").onchange = (e) => upload([...e.target.files]);
    const drop = field("drop");
    drop.ondragover = (e) => {
      e.preventDefault();
      drop.classList.add("over");
    };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = (e) => {
      e.preventDefault();
      drop.classList.remove("over");
      upload([...e.dataTransfer.files]);
    };
    function filter(q = "") {
      const list = files.filter((x) =>
        x.name.toLowerCase().includes(q.toLowerCase()),
      );
      field("rows").innerHTML = list.length
        ? '<div class="of-scroll"><table><thead><tr><th>文件名称</th><th>当前版本</th><th>大小</th><th>最后修改</th><th>操作</th></tr></thead><tbody>' +
          list
            .map(
              (x, i) =>
                `<tr><td><button class="of-name" id="of-open${i}">${icon(x.fmt)}${esc(x.name)}</button></td><td>v${x.rev} · ${esc(x.action)}</td><td>${size(x.size)}</td><td>${date(x.stamp)}</td><td>${button("dl" + i, "下载", "link")}${button("del" + i, "删除", "link")}</td></tr>`,
            )
            .join("") +
          "</tbody></table></div>"
        : '<div class="of-empty">' +
          (q
            ? "未找到匹配的文档"
            : "还没有文档。上传文件或选择上面的模板开始。") +
          "</div>";
      list.forEach((x, i) => {
        run("open" + i, () => open(x.id));
        run("dl" + i, () => download(x.id, x.rev, x.name));
        run("del" + i, async () => {
          if (
            confirm(
              "永久删除「" +
                x.name +
                "」及所有版本？已提交的模型任务记录仍会保留。",
            )
          ) {
            await blob(x.id + "?base=" + x.rev, { method: "DELETE" });
            if (id === epoch) await start();
          }
        });
      });
    }
    filter();
    field("search").oninput = (e) => filter(e.target.value);
  }
  function create(f, text = "", name = "") {
    const x = formats[f];
    const v =
      mount(`<div class="of-compose">${button("back", "‹ 我的文档", "link")}<div class="of-head"><h1>${icon(f)} 新建 ${x[0]}</h1>${button("sample", "填入示例")}</div>
      <label>文件名<input id="of-title" maxlength="100" value="${esc(name || x[3])}"></label>
      <label>正文<small>${x[4]}</small><textarea id="of-body" placeholder="输入正文或填入示例"></textarea></label>
      <div class="row">${button("make", "生成并预览", "blue")}<small>保存为独立的 .${f} 文件</small></div></div>`);
    field("body").value = text;
    back("back", start);
    field("root").oninput = () => (dirty = true);
    field("sample").onclick = () => {
      if (!field("body").value || confirm("用示例替换当前正文？")) {
        field("body").value = x[5];
        dirty = true;
      }
    };
    if (f === "xlsx")
      field("body").onkeydown = (e) => {
        if (e.key === "Tab" && !e.shiftKey) {
          e.preventDefault();
          e.target.setRangeText(
            "\t",
            e.target.selectionStart,
            e.target.selectionEnd,
            "end",
          );
          dirty = true;
        }
      };
    run("make", async () => {
      const text = field("body").value,
        name = field("title").value.trim();
      if (!name || !text.trim()) throw Error("请填写文件名和正文");
      const r = await api("office/new", { fmt: f, text, name });
      if (v === epoch) await open(r.id);
    });
  }
  async function open(fid, rev = 0) {
    const pending = epoch;
    const doc = await api("office/" + fid + "?rev=" + rev);
    if (pending !== epoch) return;
    const { fmt, name, items, labels, pages, latest } = doc;
    rev = doc.rev;
    const old = rev !== latest;
    let group = 0,
      num = 1,
      offset = 0,
      serial = 0;
    const patch = new Map(),
      originals = new Map(items.map((x) => [x[0], x[3]]));
    const v =
      mount(`<div class="of-head">${button("back", "‹ 我的文档", "link")}<div class="grow"></div><select id="of-version" aria-label="版本">${doc.versions.map((r) => '<option value="' + r.rev + '" ' + (rev === r.rev ? "selected" : "") + ">v" + r.rev + " · " + esc(r.action) + " · " + date(r.stamp) + "</option>").join("")}</select>
      ${old ? button("restore", "恢复此版本") : ""}${fmt !== "pdf" ? button("asPdf", "导出 PDF") : ""}${button("download", "下载", "blue")}</div>
      <h1 class="of-filename">${icon(fmt)}${esc(name)}</h1>
      <div class="of-work"><div class="of-paper"><div class="of-head"><small>${esc(doc.mode)} · v${rev}</small><div class="grow"></div>${button("prev", "‹")}<span id="of-counter"></span>${button("next", "›")}</div><div id="of-view" aria-live="polite"></div></div>
      <div class="of-panel"><div class="of-tabs">${button("edit", old ? "提取内容" : "编辑内容", "chosen")}${button("ai", "日常办公智能体")}</div>
      <div id="of-fields"><div class="row"><select aria-label="内容分组" id="of-group">${labels.map((x, i) => '<option value="' + i + '">' + esc(x) + "</option>").join("")}</select><small>${items.length} 个可编辑项</small></div>
      ${fmt === "pdf" ? button("ocr", "识别选定页文字 · OCR") : ""}<div id="of-blocks"></div><div class="of-head" id="of-paging">${button("less", "上一批")}<small id="of-count"></small>${button("more", "下一批")}</div>
      ${
        old
          ? "<p>历史版本只读。恢复后生成一个新的当前版本。</p>"
          : `
      ${fmt === "xlsx" ? '<div class="row"><input id="of-addr" placeholder="坐标 A1" aria-label="单元格坐标"><input id="of-value" placeholder="值或公式" aria-label="单元格内容">' + button("put", "写入") + '</div><small id="of-staged"></small>' : ""}
      ${fmt === "pdf" ? '<details><summary>在当前选定页加文字</summary><div class="row">左距 % <input type="number" min="0" max="96" id="of-x" value="10"> 上距 % <input type="number" min="0" max="96" id="of-y" value="10"></div><input id="of-note" placeholder="输入批注文字" maxlength="1000"></details>' : ""}
      <label>追加${{ pdf: "页面", pptx: "幻灯片", docx: "段落", xlsx: "表格行" }[fmt]}<textarea id="of-append" placeholder="${esc(fmt === "docx" ? "每行一个段落" : formats[fmt][4])}"></textarea></label>
      <small>${fmt === "pdf" ? "替换文字会清除原文本块，重排后请核对版面。扫描件可加字或追加页面。" : "修改文字可能改变局部格式，请在新版本中核对版面。"}</small>
      <div class="row">${button("save", "保存为新版本", "blue")}<small id="of-state">原件保留</small></div>`
      }</div>
      <div id="of-agent" hidden><label>任务要求<textarea id="of-goal">整理为会议纪要，列出决议、待办、负责人和截止时间。</textarea></label>
      <label>选送材料<small>使用已保存版本。可删改选段，最多 10,000 字。</small><textarea id="of-excerpt"></textarea></label>
      <small id="of-limit"></small><div class="row">${button("draft", "提交内网模型", "blue")}${button("refill", "载入当前分组")}</div>
      <small>仅提交上方材料和任务要求。任务会保存在「我的任务」，按现有权限可供管理员评审。</small>
      <p id="of-job" role="status"></p><label>草稿<textarea id="of-answer" placeholder="可手动粘贴或编辑草稿"></textarea></label>
      <div class="row"><select id="of-format">${Object.entries(formats)
        .map(([k, x]) => '<option value="' + k + '">' + x[0] + "</option>")
        .join("")}</select>${button("use", "用草稿新建")}</div></div>
      </div></div>`);
    back("back", start);
    field("version").onchange = async (e) => {
      if (!dirty || confirm("离开未保存的编辑？"))
        await open(fid, Number(e.target.value));
      else e.target.value = rev;
    };
    run("download", () => download(fid, rev, name));
    if (fmt !== "pdf") run("asPdf", () => download(fid, rev, name, true));
    if (old)
      run("restore", async () => {
        await api(
          "office/" + fid + "/restore?rev=" + rev + "&base=" + latest,
          {},
        );
        if (v === epoch) await open(fid);
      });
    async function view() {
      const token = ++serial;
      field("counter").textContent = num + " / " + pages;
      field("prev").disabled = num === 1;
      field("next").disabled = num === pages;
      field("view").textContent = "正在渲染…";
      try {
        const pic = await (
          await blob(fid + "/page?n=" + num + "&rev=" + rev)
        ).blob();
        if (epoch !== v || token !== serial) return;
        release();
        url = URL.createObjectURL(pic);
        field("view").innerHTML =
          '<img alt="文档第 ' + num + ' 页" src="' + url + '">';
      } catch (e) {
        if (epoch === v && token === serial)
          field("view").textContent = e.message;
      }
    }
    function sync(d) {
      num += d;
      view();
      if (fmt === "pdf" && !field("note")?.value) {
        field("group").value = group = num - 1;
        offset = 0;
        blocks();
      }
    }
    field("prev").onclick = () => sync(-1);
    field("next").onclick = () => sync(1);
    function changed(k, s) {
      if (s === originals.get(k)) patch.delete(k);
      else patch.set(k, s);
      dirty = true;
      field("state").textContent = patch.size + " 项修改待保存";
    }
    function blocks() {
      const list = items.filter((x) => x[1] === group);
      const slice = list.slice(offset, offset + 30);
      field("blocks").innerHTML =
        slice
          .map(
            (x, i) =>
              "<label>" +
              esc(x[2]) +
              "<textarea " +
              (old ? "readonly" : "") +
              ' id="of-b' +
              i +
              '" rows="1"></textarea></label>',
          )
          .join("") || "<p>未找到可编辑文字，仍可预览原页或追加内容。</p>";
      slice.forEach(([k, , , s], i) => {
        const el = field("b" + i);
        el.value = patch.get(k) ?? s;
        el.style.height =
          Math.min(165, Math.max(38, el.scrollHeight + 4)) + "px";
        el.oninput = () => changed(k, el.value);
      });
      field("paging").hidden = list.length <= 30;
      field("less").disabled = !offset;
      field("more").disabled = offset + 30 >= list.length;
      field("count").textContent =
        offset + 1 + "–" + (offset + slice.length) + " / " + list.length;
    }
    field("less").onclick = () => {
      offset -= 30;
      blocks();
    };
    field("more").onclick = () => {
      offset += 30;
      blocks();
    };
    field("group").onchange = (e) => {
      if ((field("append")?.value && fmt === "xlsx") || field("note")?.value) {
        notify("请先保存或清空当前分组的追加内容");
        e.target.value = group;
        return;
      }
      group = Number(e.target.value);
      offset = 0;
      blocks();
      if (fmt === "pdf" || (fmt === "pptx" && pages === labels.length)) {
        num = group + 1;
        view();
      }
    };
    if (!old) {
      field("append").oninput = () => (dirty = true);
      if (fmt === "pdf") field("note").oninput = () => (dirty = true);
      if (fmt === "xlsx")
        field("append").onkeydown = (e) => {
          if (e.key === "Tab" && !e.shiftKey) {
            e.preventDefault();
            e.target.setRangeText(
              "\t",
              e.target.selectionStart,
              e.target.selectionEnd,
              "end",
            );
            dirty = true;
          }
        };
      if (fmt === "xlsx")
        run("put", () => {
          const addr = field("addr").value.toUpperCase().trim();
          if (!/^[A-Z]{1,3}[1-9]\d{0,6}$/.test(addr))
            throw Error("请输入有效坐标，如 B3");
          changed(group + ":" + addr, field("value").value);
          field("staged").textContent =
            labels[group] + " · " + addr + " 已暂存，点击保存后生效";
          field("addr").value = field("value").value = "";
          blocks();
        });
      run("save", async () => {
        const req = {
          base: rev,
          changes: Object.fromEntries(patch),
          text: field("append").value,
          group,
        };
        if (field("note")?.value)
          req.note = {
            x: +field("x").value / 100,
            y: +field("y").value / 100,
            text: field("note").value,
          };
        if (fmt === "xlsx" && (field("value").value || field("addr").value))
          throw Error("请先点击写入，或清空单元格坐标和值");
        if (!req.text.trim() && !req.note && !patch.size)
          throw Error("尚无修改");
        field("fields").inert = true;
        try {
          await api("office/" + fid + "/edit", req);
          if (v === epoch) {
            await open(fid);
            notify("已保存新版本");
          }
        } finally {
          if (v === epoch) field("fields").inert = false;
        }
      });
    }
    function tab(ai) {
      field("fields").hidden = ai;
      field("agent").hidden = !ai;
      field("edit").classList.toggle("chosen", !ai);
      field("ai").classList.toggle("chosen", ai);
    }
    function count() {
      const length = field("excerpt").value.length;
      field("limit").textContent =
        length.toLocaleString() +
        " / 10,000 字" +
        (length > 10000 ? " · 请选取关键段落，系统不会自动截断" : "");
    }
    function fill(all) {
      field("excerpt").value = items
        .filter((x) => all || x[1] === group)
        .map(([, n, k, t]) => labels[n] + " · " + k + "　" + t)
        .join("\n");
      count();
    }
    if (fmt === "pdf")
      run("ocr", async () => {
        const n = group + 1;
        const r = await api(
          "office/" + fid + "/ocr?rev=" + rev + "&n=" + n,
          {},
        );
        if (epoch !== v) return;
        if (!r.text)
          return notify("未识别到文字，请检查图片清晰度及 OCR 语言包");
        tab(true);
        field("excerpt").value = r.text;
        count();
        field("job").textContent =
          "第 " +
          n +
          " 页本地 OCR · " +
          r.languages +
          " · 请核对文字，尚未提交模型";
      });
    field("excerpt").oninput = count;
    field("refill").onclick = () => fill(false);
    field("edit").onclick = () => tab(false);
    field("ai").onclick = () => {
      tab(true);
      if (!field("excerpt").value) fill(true);
    };
    run("draft", async () => {
      const goal = field("goal").value.trim(),
        excerpt = field("excerpt").value.trim();
      if (!goal || !excerpt || goal.length > 800 || excerpt.length > 10000)
        throw Error("请填写任务和材料并检查字数");
      const r = await api("office/" + fid + "/draft", { rev, goal, excerpt });
      for (let i = 0; i < 120 && epoch === v; i++) {
        const job = await api("job/" + r.id);
        if (epoch !== v) return;
        field("job").textContent =
          labelsJob(job.status) + " · " + r.id.slice(0, 8);
        if (job.status === "done") {
          field("answer").value = job.output;
          return;
        }
        if (!["running", "queued"].includes(job.status)) {
          field("job").textContent = job.output || "任务失败";
          return;
        }
        await new Promise((res) => setTimeout(res, 1500));
      }
      if (epoch === v)
        field("job").textContent = "任务还在处理，可在我的任务中查看结果。";
    });
    field("use").onclick = () => {
      const ans = field("answer").value;
      if (!ans.trim()) return notify("请先生成或填写草稿");
      if (leave(true))
        create(
          field("format").value,
          ans,
          name.replace(/\.[^.]*$/, "").slice(0, 90) + "-草稿",
        );
    };
    blocks();
    view();
  }
  function labelsJob(s) {
    return labels[s] || s;
  }
  if (window.addEventListener)
    window.addEventListener("beforeunload", (e) => {
      if (dirty) {
        e.preventDefault();
        e.returnValue = "";
      }
    });
  return { start, leave };
})();
