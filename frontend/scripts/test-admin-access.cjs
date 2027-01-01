// 在 frontend 运行 node scripts/test-admin-access.cjs。只替换网页环境和网络，执行实际的路由守卫及 WinCC 设置页。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const { createPinia, defineStore, setActivePinia } = require('pinia')
const { createMemoryHistory, createRouter } = require('vue-router')
const read = file => fs.readFileSync(__dirname + '/../' + file + '.js', 'utf8')
const src = file => read('src/' + file).replace(/^import .*|^export default .*|^export /gm, '')
const localStorage = { getItem: () => null }

async function routes() {
  setActivePinia(createPinia())
  let guard
  const env = vm.createContext({ defineStore, localStorage, getDept: () => null, ROSTER_PERMS: [],
    createWebHistory: createMemoryHistory, trackUnit() {},
    createRouter(opts) {
      const router = createRouter(opts)
      router.beforeEach = fn => { guard = fn }
      return router
    } })
  const { auth, router } = vm.runInContext(src('stores/auth') + '\n' + src('router') + '\n;({ auth: useAuth(), router })', env)
  const visit = name => guard(router.resolve({ name }), { name: 'test' })
  auth.user = { role: 'admin' } // 旧服务
  assert.ok(auth.isOps && auth.isCompanyAdmin && auth.can('task.view'))
  auth.user = { role: 'admin', system_ops: true, company_admin: false }
  assert.ok(auth.opsOnly && !auth.can('task.view') && !auth.isAreaAdmin)
  for (const name of ['settings', 'users', 'wincc', 'change-password']) assert.equal(await visit(name), true)
  for (const name of ['home', 'roles', 'org', 'audit', 'company-ask', 'unit-mes']) assert.equal((await visit(name)).name, 'settings')
  auth.user.must_change_password = true
  assert.equal((await visit('settings')).name, 'change-password')
  auth.user = { role: 'admin', system_ops: false, company_admin: true }
  assert.ok(!auth.isOps && auth.isCompanyAdmin && auth.can('task.view'))
  for (const name of ['settings', 'roles', 'users', 'org', 'wincc', 'audit']) assert.equal(await visit(name), true)
  auth.user = { role: 'staff', system_ops: true, company_admin: true }
  assert.ok(!auth.isOps && !auth.isCompanyAdmin)
  for (const name of ['settings', 'users', 'roles', 'org', 'audit']) assert.equal((await visit(name)).name, 'home')
}

async function wincc(plant) {
  const calls = [], timers = []
  const element = () => ({ append() {}, replaceChildren() {}, setAttribute() {} })
  const document = { documentElement: {}, getElementById: () => null, createElement: element, querySelector: element }
  const data = {
    '/meta': { ops_only: true, is_admin: true, sources: [], output_points: [{ id: plant }] },
    '/settings': { sources: [], retired_sources: [] }, '/bots': { items: [] },
    '/sources/diagnostics': [], '/out/clients': [], '/out/pushes': [],
  }
  const env = vm.createContext({ localStorage, window: {}, document, addEventListener() {}, matchMedia: () => ({}), structuredClone,
    URLSearchParams, AbortSignal, location: { search: '?lang=sr&plant_id=' + plant },
    setInterval: (_, ms) => timers.push(ms), async fetch(path) {
      calls.push(path)
      return { ok: true, json: () => data[path.split('?')[0].slice('/api/wincc'.length)] }
    } })
  for (const file of ['i18n', 'app', 'pages', 'out']) vm.runInContext(read('public/wincc-app/' + file), env)
  const app = env.window.winccApp
  app.kb = { keep: () => () => {} }
  await app.start()
  await app.go('flow')
  assert.equal(app.tab, 'settings')
  assert.ok(app.byId.has(plant))
  assert.deepEqual(calls.sort(), Object.keys(data).map(k => '/api/wincc' + k + '?plant_id=' + plant).sort())
  assert.deepEqual(timers, [5000]) // 只刷新接收诊断，不轮询实时数据
}

Promise.all([routes(), wincc(7), wincc(9)]).then(() => console.log('admin access OK'))
