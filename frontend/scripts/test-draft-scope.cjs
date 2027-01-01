// 在 frontend 运行 node scripts/test-draft-scope.cjs。
// 只替换存储、Pinia、网络等外部依赖。模拟同一管理员切换车间，检查请求发出前的车间头。
const fs = require('node:fs'), vm = require('node:vm')
const read = file => fs.readFileSync(__dirname+'/../src/'+file+'.js','utf8').replace(/^import .*$/gm,'').replace(/^export /gm,'')
const assert = require('node:assert/strict')
const auth = {user:{id:7},dept:1}
const storage = {token:'test-only',dept:'1'}
let pending, request, intercept
const api = {interceptors:{request:{use:fn=>intercept=fn}},
  post:async(url,data,cfg)=>{ request=intercept({headers:{},...cfg,url,data});return {data:{id:123}} }}
const env = vm.createContext({
  localStorage:{getItem:k=>storage[k]},navigator:{onLine:false},
  defineStore:(_,s)=>Object.assign(s.state(),s.actions),useAuth:()=>auth,
  axios:{create:()=>api},putEntry:async e=>{pending=structuredClone(e)},
  getEntries:async()=>pending?[structuredClone(pending)]:[], deleteEntry:async()=>{pending=null},
  isNetworkError:err=>!err.response, setTimeout,clearTimeout
})
const source = read('dept')+'\n'+read('api').split('api.interceptors.response.use')[0]+'\n'+read('stores/outbox')+'\nuseOutbox'
const box=vm.runInContext(source,env)
;(async()=>{
  await box.submitTask({client_id:'test',content:'test',planned_at:'2027-01-01T09:00:00+01:00',plan_auto:true},[])
  if(!pending || request) throw Error('应先排队')
  auth.dept=2; storage.dept='2'; env.navigator.onLine=true
  auth.user.id=8
  assert.equal(await box.syncEntry(pending),null)
  assert.equal(request,undefined)
  auth.user.id=7
  await box.syncEntry(pending)
  console.log('入队车间 1，恢复网络时车间 2，实际请求头',request.headers['X-Department'])
  assert.equal(request.headers['X-Department'], '1')
  assert.equal(request.headers['X-Pinned-Department'], '1')
  assert.equal(pending, null)
  request = null
  pending = { type:'task', user_id:7, key:'legacy', task:{ plan_auto:true, planned_at:'2027-01-01' }, photos:[] }
  await assert.rejects(box.syncEntry(pending), /draft department required/)
  assert.equal(request, null)
  assert.equal(pending.error, 'draft department required')
  await box.bindDepartment('legacy', 2)
  assert.equal(request.headers['X-Department'], '2')
  assert.equal(pending, null)
  const rules = vm.runInNewContext(read('sw').split('const NO_CACHE = ')[1].split('const photoScopes')[0])
  const excluded = path => rules.some(r => r.test(new URL(path, 'https://example.org').pathname))
  assert.equal(excluded('/api/roles?all=true'), false) // 离线值班人员面板仍可取角色名
  for (const path of ['audit', 'feishu/bots', 'area-roster', 'analysis', 'assistant/history']) {
    assert.equal(excluded('/api/' + path), true)
  }
  const sw = read('sw').split('async function scopedKey')[1].split('const apiPartition')[0]
  const {key, photoPartition} = vm.runInNewContext('async function scopedKey'+sw+'\n;({key:scopedKey, photoPartition})', {URL,crypto:require('node:crypto').webcrypto,TextEncoder})
  const req = (user,dept)=>new Request('https://example.org/api/duty',{headers:{Authorization:user,'X-Department':dept}})
  const a=await key(req('alice','1'))
  assert.notEqual(a,await key(req('alice','2')))
  assert.notEqual(a,await key(req('bob','1')))
  assert.ok(!a.includes('alice'))
  const photo = (sig,scope)=>photoPartition.cacheKeyWillBeUsed({
    request:new Request('https://example.org/api/files/x?sig='+sig),params:{scope:Promise.resolve(scope)}
  })
  assert.notEqual(await photo('a','scope1'),await photo('a','scope2'))
  assert.equal(await photo('a','scope1'),await photo('b','scope1'))
  console.log('旧预订确认、换人和缓存隔离正常')
})().catch(err=>{console.error(err);process.exitCode=2})
