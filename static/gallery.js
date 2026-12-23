// Local prompt blueprints. No remote template assets or cloud provisioning.
const adminTemplates = [
  ["电商营销视频生成","营销策划","视频导演","根据产品卖点和目标人群，规划短视频脚本、分镜与投放文案。","一款面向通勤人群的轻量背包，15 秒","逐镜列出时长、构图、字幕和旁白，核对总时长。"],
  ["智能问数助手","数据分析","SQL","从业务问题出发，梳理数据口径，生成查询并解读提供的数据。","订单表 orders 有日期 dt 和金额 amount，按月统计销售额","确认表和字段，给出只读 SQL、口径和异常检查。没有结果时不要编造数值。"],
  ["漫剧生成","角色设定","故事分镜","将故事大纲拆成角色卡、场景、对白和连续镜头。","一只猫在海边捡到来自未来的信","写出三幕剧情和六个镜头，保持角色外观一致。"],
  ["门店巡检助手","门店管理","巡检报告","归纳门店记录中的问题，按优先级整理整改计划与复查标准。","货架缺少标签，冷柜温度记录缺两天","按证据、影响、负责人岗位、整改期限和复查方式制表。"],
  ["餐厅智能点餐助手","餐饮","订单确认","根据菜单、预算与忌口组合菜品，核算订单金额。","两人预算 80 元，菜单有面 22 元、青菜 16 元、汤 18 元","列明数量、单价与总价，询问忌口，不代为下单。"],
  ["智能运维助手","运维","日志","依据告警时间线分析异常，列出下一步排查建议。","发布后接口 P95 从 200ms 变为 900ms","区分事实与假设，按优先级给出只读核查步骤和恢复标准。"],
  ["客户服务智能体助手","客服","售后","识别用户诉求，生成回复和需要转交人工的事项。","客户反馈收货后缺少配件","先回应诉求，再列出最少必要信息，避免承诺未经确认的政策。"],
  ["智能旅行助理","旅行","行程规划","按天安排路线、交通和预算，提供天气变化时的备选计划。","杭州周末两日，喜欢博物馆和步行","估算路程和开销，列出需自行确认的开放时间。"],
  ["智能代码生成助手","开发","代码","将需求转成可验证的函数和测试，标明边界条件。","Python 对字符串列表按首次出现顺序去重","给出实现、复杂度、异常处理与三个测试用例。"],
  ["绘影故事视频精灵","绘本","视频脚本","把故事主题改写为儿童绘本脚本和配音说明。","小雨滴第一次旅行","逐页输出画面提示词、旁白和转场，统一色调。"],
  ["内容安全审核助手","审核","风险分类","按给定规范标注文本风险，提供依据和修改建议。","规范禁止绝对化宣传，文案为全网第一","逐条引用规范，标出待复核项并给出改写。"],
  ["股票智能分析助手","财报","趋势分析","整理已提供的财务指标，说明变化与数据限制。","某公司连续三年收入为 80、100、110 万元","计算同比，列出缺失信息，避免预测价格或提供买卖指令。"],
  ["Agent 与知识库","RAG","检索","从当前成员的知识文档中检索相关片段。","出差报销流程","","检索"],
  ["Agent 与记忆库","ReMe","记忆","用关键词召回已保存的个人记忆。","我的写作偏好","","ReMe"],
  ["Hello World Agent","对话","入门","练习最简单的问答。","你好，你可以做什么？","用两句话介绍能力和限制。"],
  ["多 Agents 协作","角色","协作","练习把任务拆成不同角色的职责。","为团队制定读书会计划","模拟规划、执行、复核三个角色，输出汇总方案。"],
  ["多媒体创作","图片","视频","编写可供内网创作工具使用的素材提示词。","清晨的江南水乡","输出静态画面和动态运镜两组提示词。"],
  ["Agent Callback 能力","回调","事件","设计智能体运行前后的事件处理。","记录每次调用耗时","给出回调伪代码、错误路径和脱敏策略。"],
  ["Agent Skills","技能","复用","提炼可复用的技能指令。","把会议纪要转换成行动清单","按触发条件、输入、操作、输出和示例整理。"],
  ["A2A Agent 协作","A2A","协议","设计跨智能体任务交接示例。","让翻译助手把结果交给校对助手","给出请求、响应和失败重试示例，不实际发送。"]
].map(([name,a,b,desc,sample,rule,kind],i) => ({
  name,a,b,desc,sample,rule,kind,group:i<12?"场景模板":"入门模板"
}));

const userTemplates = [
  {
    name:"装备维修保障智能体", a:"故障分析", b:"维修工单",
    desc:"根据故障现象和维保记录，整理排查清单、备件需求和复验项目。",
    sample:"空压机 A-03 本周两次高温停机，上次保养更换了空气滤芯。请整理维修工单，列出需要补查的记录。",
    rule:"按设备编号、故障时间线、已知现象、待验证原因和所需证据整理工单。列出待核对的备件和复验项目。缺少手册依据时不推定故障结论、备件型号或验收阈值，交由维修人员确认。",
    hue:217, icon:"M52 15l-11 11-7-7L45 8a16 16 0 0 0-21 20L9 43a8 8 0 0 0 12 12l15-15a16 16 0 0 0 16-25Z M16 48l1-1"
  },
  {
    name:"流程运营管控智能体", a:"流程监控", b:"超时预警",
    desc:"对照流程时限和节点记录，找出积压环节，按优先级列出督办事项。",
    sample:"采购审批限时 24 小时。单据 A 在部门审核停留 30 小时，B 在财务复核停留 21 小时，C 缺少进入时间。请按剩余时限安排督办。",
    rule:"按单据列出当前节点、时限、已用时间、剩余或超时时长。先列超时项，再按剩余时间升序排列。单列信息不足项，给出需要补录的字段。为各项建议跟进岗位、动作和复查时间，不声称已催办。",
    hue:174, icon:"M7 8h18v14H7Z M39 42h18v14H39Z M25 15h23v18m-7-7 7 7 7-7 M39 49H16V31m-7 7 7-7 7 7"
  },
  {
    name:"MBSE需求管理智能体", a:"需求追溯", b:"验证矩阵",
    desc:"将原始需求拆成可验证的条目，建立需求、模型元素与测试用例的追溯矩阵。",
    sample:"需求 REQ-01：监测系统应在检测到异常后 2 秒内显示告警，并保存告警记录。现有模块为告警界面和事件存储，用例 TC-01 检查告警显示延迟。请分析验证覆盖情况。",
    rule:"保留原始需求编号和来源，按单一职责拆分子需求。以表格列出父子需求、模型元素、验证方法、验收准则和用例编号。区分已有关系与建议关系，指出未覆盖项及歧义。缺失的阈值、编号或模型关系标为待确认。",
    hue:256, icon:"M22 6h20v14H22Z M5 43h20v14H5Z M39 43h20v14H39Z M32 20v11M15 43V31h34v12"
  },
  {
    name:"日常办公智能体", a:"会议纪要", b:"公文写作",
    desc:"从会议记录中提炼决议和待办，起草通知、工作周报与跟进邮件。",
    sample:"项目例会决定周五评审新版方案。小陈周三前汇总意见，小李负责更新文档，评审地点待定。请整理会议纪要，并起草评审通知。",
    rule:"根据用户要求选择纪要、通知、周报或邮件格式。区分已确认决议和待讨论事项。按任务、负责人、截止时间和交付物整理待办，未提供的内容标为待确认。仅输出草稿，不代发。",
    hue:199, icon:"M14 6h23l13 13v39H14Z M37 6v14h13 M23 30h18 M23 39h18 M23 48h10"
  }
].map(item => ({...item,group:"业务智能体"}));

function galleryItems() {
  return admin ? adminTemplates : userTemplates;
}

function galleryArt(item,i) {
  const {a,b,icon,hue} = item;
  if (icon) return `<span class="g-symbol" aria-hidden="true" style="--h:${hue}">
    <svg viewBox="0 0 64 64"><path d="${icon}" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></svg>
  </span>`;
  const icons = ["M17 23H43V44H17Z M43 30L53 24V43L43 37","M14 48V33H21V48Z M29 48V15H36V48Z M44 48V24H51V48Z","M23 14L51 32L23 50Z","M17 33L28 44L49 19","M14 31H50M18 38H46M21 45H43","M9 33H21L28 17L37 47L44 33H56","M12 16H52V42H30L19 51V42H12Z","M10 30L53 11L37 53L30 36Z","M23 18L9 32L23 46M41 18L55 32L41 46M36 13L28 51"];
  return `<span class="ga" aria-hidden="true" style="--h:${[218,234,204,220,258,198][i%6]}">
    <span class="ga-label">${a}</span><span class="ga-label">${b}</span>
    <span class="ga-sheet"></span><span class="ga-icon"><svg viewBox="0 0 64 64"><path d="${icons[i%icons.length]}" fill="none" stroke="white" stroke-width="4" stroke-linejoin="round"/></svg></span>
  </span>`;
}

function showGallery(query = "", offset = 0) {
  const items = galleryItems();
  const groups = [...new Set(items.map(item => item.group))];
  main.innerHTML = `<div class="gallery${admin?"":" g-user"}">
    <div class="center"><h1>应用广场</h1><small>${admin?"从入门示例到业务场景，使用模板创建内网智能体":"选择业务场景，查看示例并创建个人智能体"}</small>
    <input id="gSearch" type="search" aria-label="搜索模板" placeholder="请输入名称、标签或者描述进行搜索" value="${esc(query)}"></div>
    <div id="gResults" aria-live="polite"></div>
    <details><summary>工作区快捷入口</summary>${["知识库","智能体","代码沙箱","评测","记忆库","SOP","定时任务","技能"].map(x=>goBtn(x,"link")).join("")}</details>
  </div>`;
  const search = $("#gSearch");
  function filter(q) {
    const terms = q.toLowerCase().trim().split(/\s+/);
    $("#gResults").innerHTML = groups.map(group=>{
      const cards = items.map((item,i)=>{
        const {name,a,b,desc} = item;
        const keywords = [group,name,a,b,desc].join(" ").toLowerCase();
        if (item.group!==group || !terms.every(t=>keywords.includes(t))) return "";
        return `<button class="g-card" onclick="openTemplate(${i})">${galleryArt(item,i)}
          <span class="g-copy"><strong>${name}</strong><small>${admin ? (group==="入门模板"?group:"内网")+" · "+a : a+" · "+b}</small><span>${desc}</span></span></button>`;
      }).join("");
      return cards ? `<h2>${group}<small>${group==="入门模板"?"从基础能力开始练习":"选择模板查看案例与配置"}</small></h2><div class="g-list">${cards}</div>` : "";
    }).join("") || '<p class="center">没有匹配的模板。<button class="link" onclick="showGallery()">清空搜索</button></p>';
  }
  search.oninput = ()=>filter(search.value);
  filter(query);
  main.scrollTop = offset;
}

function openTemplate(i) {
  const item = galleryItems()[i];
  const {name,b,desc,sample,rule,kind="模型"} = item;
  const q = val("gSearch"), y = main.scrollTop;
  const prompt = rule ? [desc,rule,"用户输入："].join("\n") : "";
  main.scrollTop = 0;
  main.innerHTML = `<div class="gallery g-detail">
    <button class="link" id="gBack">‹ 返回应用广场</button>
    <div class="g-hero"><div><h1>${name}</h1><b>模板简介</b><p>${desc}</p>
    <div class="row">${name==="日常办公智能体"?goBtn("办公文档","blue"):""}<button class="blue" id="gSave">创建智能体</button><button id="gTest">在 Harness 调试</button><button id="gCode">查看代码</button></div></div>${galleryArt(item,i)}</div>
    <p>创建后将指令保存到个人智能体列表。调试使用「${kind}」，需在工作台点击运行。${admin?"创作类模板输出文本方案。":"调试时会同时带入模板指令和示例输入。"}</p>
    <h2>场景案例</h2><label>示例输入<textarea id="gExample" rows="3" maxlength="4000">${sample}</textarea></label>
    <label>智能体名称<input id="gName" maxlength="80" value="${name}"></label>
    <label>模板指令<textarea id="gPrompt" rows="5" maxlength="25000">${prompt||sample}</textarea></label>
    <p id="gStatus" role="status"></p></div>`;
  $("#gBack").onclick = ()=>showGallery(q,y);
  const body = ()=>({kind:"智能体",name:val("gName").trim(),body:val("gPrompt").trim()});
  $("#gCode").onclick = ()=>popup("<h2>创建智能体 · JavaScript</h2><pre style='white-space:pre-wrap'>"+esc('await api("doc", '+JSON.stringify(body(),null,2)+');')+"</pre>");
  $("#gTest").onclick = async ()=>{
    const instruction = body().body, sampleText = val("gExample").trim();
    const text = rule ? [instruction,sampleText].join("\n") : (instruction===sample ? sampleText : instruction);
    if (!text.trim()) return notify("请填写输入内容");
    await go("Harness");
    if(page==="Harness") {
      $("#kind").value = kind;
      updateMode();
      $("#text").value = text;
      if(b==="代码") $("#task").value="code";
      $("#text").focus();
    }
  };
  const save = $("#gSave"), status = $("#gStatus");
  save.onclick = async ()=>{
    const doc = body();
    if (!doc.name || !doc.body) return notify("请输入名称和指令");
    if(data.docs.some(x=>x.kind===doc.kind && x.name===doc.name)) return notify("已有同名智能体，请修改名称");
    save.disabled = true;
    try {
      const created = await api("doc",doc);
      if(save.isConnected) {
        data.docs.push({...doc,id:created.id});
        status.textContent = "已创建「"+doc.name+"」，可在智能体列表中查看。";
        save.textContent = "已创建";
      }
    } catch(e) {
      save.disabled=false;
      status.textContent=e.message;
    }
  };
}
