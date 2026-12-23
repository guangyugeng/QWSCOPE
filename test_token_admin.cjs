// Run with Node, without a browser or downloaded packages.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const app = fs.readFileSync('static/app.js','utf8')
const script = fs.readFileSync('static/token-admin/panel.js','utf8')
const flush = () => new Promise(resolve=>setImmediate(resolve))
async function run(role) {
  const nodes = {}, requests=[]
  const node = name => nodes[name] ??= {
    close(){}, classList:{remove(){},add(){},contains(){return false}}, querySelector(){return null}, innerHTML:''
  }
  const document = {querySelector:node, createElement:node, body:node('body'),head:{append(){}}}
  const main = node('main'), nav = node('nav'), body = node('content')
  const root = {isConnected:true, querySelector:()=>body}
  main.firstElementChild = root
  main.firstElementChild=root
  const state = {admin:role,t:'demo',u:'test',sessions:[{id:'1',name:'x'}],policy:{},jobs:[],
    docs:[], members:[{u:'test'}], audit:[],services:[],models:[],timers:[],totals:{}}
  const overview = {policy:{simple_output:0,cache_seconds:3600,personal_cache:false,focus_excerpt:false,revision:0,action:'observe',daily:100,warning:80,rules:[],bindings:{},paused:[],denied_tools:[]},
    tool_events:[],today:{tokens:50},total:{tokens:50,calls:1,input:45,output:5,alerts:0,blocked:0,missing:0},
    now:1751000000,series:[{bucket:0,tokens:50,input:45,output:5}],ranking:[{name:'<abc>',tokens:50,calls:1,blocked:0}],
    audit:[{at:1751000000,revision:1,actor:'test',changes:{action:'alert'}}]}
  const context = vm.createContext({
    document,window:{},location:{pathname:'/admin'},sessionStorage:{clear(){}},
    AbortController,setTimeout(){},clearTimeout,setInterval(){},URLSearchParams,structuredClone,
    fetch:async(path,opts)=>({ok:true,json:async()=>{
      requests.push(path)
      if(path.startsWith('/api/state')) return state
      if(path.startsWith('/api/governance/overview')) return overview
      if(path.startsWith('/api/governance/economy')) return {policy:overview.policy,now:overview.now,
        stats:{eligible:10,tracked_hits:7,missing:1,held:250,mean_ms:15,calls:3,trimmed:32,growth:55,hits:7,personal_hit:4,avoided:120,truncated:2}}
      if(path.startsWith('/api/governance/analysis')) return {now:overview.now,policy:{action:overview.policy.action},models:[],agents:[],tools:[],reported:[],tool_events:[],tasks:[]}
      if(path.startsWith('/api/governance/turns')) return [{at:1751000000,sid:'abc',turn:'t123',models:'M'}]
      if(path.startsWith('/api/governance/trends')) return {week:[{label:'2026-12-21',tokens:20,bucket:0}]}
      if(path.startsWith('/api/governance/events')) return [{at:1751000000,user:'<img>',agent:'A',state:'ok',decision:'allow'}]
      if(path==='/api/governance/policy') return overview.policy=JSON.parse(opts.body)
      throw Error(path)
    }})
  })
  vm.runInContext(fs.readFileSync('static/gallery.js','utf8'),context)
  vm.runInContext(fs.readFileSync('static/console.js','utf8'),context)
  vm.runInContext(script,context)
  vm.runInContext(app,context)
  await context.go('首页')
  assert.equal(nav.innerHTML.includes('Token 治理'),role)
  if (!role) return
  assert.match(nav.innerHTML,/服务治理.*网关.*Token 治理/)
  await context.go('Token 治理')
  assert.match(nav.innerHTML,/class="on" onclick="go\('Token 治理'\)"/)
  assert.match(root.innerHTML,/消耗监控.*消耗分析.*配额治理.*优化引擎.*异常治理.*策略中心/)
  assert.match(body.innerHTML,/tg-plot/)
  assert.match(body.innerHTML,/&#60;abc&#62;/)
  const click = async(dataset,form) => {
    root.onclick({target:{closest:()=>({dataset,form,classList:{contains(){return false}}})}})
    await flush()
  }
  root.onchange({target:{name:'趋势粒度',value:'week'}})
  await flush()
  assert.match(body.innerHTML,/12-21/)
  requests.length=0
  await click({session:''})
  assert.equal(requests.length,2)
  assert.match(requests[0],/view=status/)
  assert.match(body.innerHTML,/t123/)
  requests.length=0
  await click({tab:'1'})
  assert.equal(requests.length,1)
  assert.match(requests[0],/analysis.*panel=true/)
  assert.match(body.innerHTML,/成本与冗余分析/)
  requests.length=0
  await click({tab:'4'})
  assert.equal(requests.length,2)
  assert.match(requests[0],/view=incidents/)
  assert.match(body.innerHTML,/已结算/)
  assert.ok(!body.innerHTML.includes('<img>'))
  await click({tab:'2'})
  assert.match(body.innerHTML,/保存策略/)
  const controls = {action:{value:'block'},daily:{type:'number',value:'260'}}
  const form = {id:'tg-policy',reportValidity:()=>true,elements:{
    namedItem:k=>controls[k],target:{value:'test'},limit:{value:'50'},'范围':{value:'user'},dept:{value:''},proj:{value:''}}}
  await click({add:'rules'},form)
  assert.match(body.innerHTML,/test<\/td><td>50/)
  form.elements.target.value=form.elements.limit.value=''
  await click({toggle:'0'},form)
  assert.match(body.innerHTML,/已停用/)
  root.onsubmit({target:form,preventDefault(){}})
  await flush()
  assert.equal(overview.policy.rules[0].limit,50)
  assert.equal(overview.policy.action,'block')
  assert.equal(overview.policy.daily,260)
  await click({tab:'3'})
  assert.match(body.innerHTML,/工具拦截/)
  assert.match(body.innerHTML,/本人跨会话精确复用/)
  assert.match(body.innerHTML,/-23 B/)
  assert.match(body.innerHTML,/7 次/)
  assert.match(body.innerHTML,/输出触顶/)
  assert.match(body.innerHTML,/命中率 70.0%/)
  assert.match(body.innerHTML,/缺用量预留/)
  await click({tab:'4',issue:'missing'})
  assert.match(requests.at(-1),/issue=missing/)
  assert.match(body.innerHTML,/平台 · 缺用量/)
  assert.doesNotMatch(body.innerHTML,/暂停与恢复/)
  await click({tab:'3'})
  Object.assign(controls,{simple_output:{type:'number',value:'192'},personal_cache:{type:'checkbox',checked:true}})
  root.onsubmit({target:form,preventDefault(){}})
  await flush()
  assert.equal(overview.policy.simple_output,192)
  assert.equal(overview.policy.personal_cache,true)
  assert.equal(overview.policy.rules[0].enabled,false)
  await click({tab:'5'})
  assert.match(requests.at(-1),/view=audit/)
  assert.match(body.innerHTML,/策略审计/)
  assert.match(body.innerHTML,/超额预警/)
}
run(false).then(()=>run(true)).then(()=>console.log("Token 管理页渲染与策略交互通过"))
