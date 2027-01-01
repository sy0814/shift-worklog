// 在 frontend 运行 node scripts/test-topology-scope.cjs。两个窗口共用浏览器存储，网络只记请求。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const read = (app, file) => fs.readFileSync(__dirname + '/../public/' + app + '-app/' + file + '.js', 'utf8')
const token = (sub, exp) => 'demo.' + Buffer.from(JSON.stringify({ sub: String(sub), exp })).toString('base64url') + '.test'
const storage = new Map([['token', token(7, 1)], ['camera-topology.u7', '[{"id":"draft"}]'],
  ['camera-topology.u7.base', '3'], ['ptopo-draft-v1-server-7', 'original'], ['topology.cam.type', 'Demo']])
const localStorage = { getItem: k => storage.get(k) ?? null, setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) }

async function frame(app, id) {
  let start
  const calls = []
  const document = {
    currentScript: { dataset: {} }, querySelector: () => true,
    addEventListener: (_, fn) => { start = fn },
    getElementById: k => k === 'hostWait' ? { remove() {} } : null, createElement: () => ({}),
    body: { classList: { toggle() {}, remove() {} }, append: script => script.onload() },
  }
  const location = { origin: 'https://example.invalid', search: '?plant_id=' + id + '&department=' + (id + 10) }
  async function fetch(path, opt) {
    const url = new URL(path, location.origin)
    assert.equal(url.searchParams.get('plant_id'), String(id))
    assert.equal(opt.headers.Authorization, 'Bearer ' + storage.get('token'))
    if (url.pathname.includes('/photos/')) assert.equal(opt.cache ?? 'default', 'default')
    else {
      assert.equal(opt.cache, 'no-store')
      assert.equal(opt.headers['X-Department'], String(id + 10))
    }
    const body = opt.body && JSON.parse(opt.body)
    if (body) assert.equal(body.plant_id, id)
    calls.push([url.pathname, body])
    return { ok: true, json: () => ({ user_id: 7, plant_id: id, legacy_plant: id === 9, can_edit: true,
      version: body ? 4 : 3, data: {}, nodes: [{ camType: 'Demo' }], photos: {}, texts: {}, device_max: id }) }
  }
  const window = { addEventListener() {} }
  window.parent = window
  const env = vm.createContext({ window, document, localStorage, location, fetch, URL, URLSearchParams, atob, crypto: { randomUUID() {} }, L3: x => x })
  const host = vm.runInContext(read(app, 'host') + '\nHOST', env)
  const source = read(app, 'app')
  new vm.Script(source)
  if (app === 'camera') await start()
  else {
    await host.load()
    const drafts = source.slice(source.indexOf('const draftKey ='), source.indexOf('function checkDraft()'))
    host.key = vm.runInContext(drafts + '\ndraftKey()', env)
  }
  return { host, calls }
}

;(async () => {
  for (const app of ['topology', 'camera']) {
    const { host: a, calls } = await frame(app, 9)
    const { host: b, calls: other } = await frame(app, 12)
    assert.notEqual(a.key, b.key)
    assert.equal(storage.get(a.key), app === 'camera' ? '[{"id":"draft"}]' : 'original')
    assert.equal(storage.has(b.key), false)
    storage.set(b.key, 'other')
    storage.set('token', token(7, 2)) // 另一个窗口同账号重新登录，必须用新令牌存原厂的改动
    if (app === 'camera') {
      assert.equal(storage.get(a.key + '.cam.type'), 'Demo')
      assert.equal(storage.has(b.key + '.cam.type'), false)
      assert.equal(storage.get(b.key + '.maxDevice'), '12')
      await a.readPhoto('/api/camera-topology/photos/D01?plant_id=9&thumb=1')
      assert.throws(() => b.readPhoto('/api/camera-topology/photos/D01?plant_id=9'))
      await a.put([], 20)
      assert.equal(storage.get(a.key + '.base'), '4')
      assert.equal(storage.get(b.key + '.base'), '3')
    } else await a.save({})
    assert.equal(calls.at(-1)[1].base_version, 3)
    assert.equal(b.version, 3)
    await a.transfer(app === 'camera' ? 'camera_backup' : 'topology_xlsx')
    assert.equal(calls.at(-1)[0], '/api/transfers')
    const before = other.length
    for (const next of [token(8, 3), 'invalid', null]) {
      storage.set('token', next)
      await assert.rejects(() => app === 'camera' ? b.put([], 21) : b.save({}))
      await assert.rejects(() => b.transfer(app === 'camera' ? 'camera_backup' : 'topology_xlsx'))
      if (app === 'camera') assert.throws(() => b.readPhoto('/api/camera-topology/photos/D01?plant_id=12'))
      assert.equal(other.length, before)
      assert.equal(storage.get(b.key), 'other')
    }
    storage.set('token', token(7, 1))
  }
  console.log('两张图的旧草稿、切厂、版本、照片缓存、导出、同账号换令牌和换账号检查通过')
})().catch(err => { console.error(err); process.exitCode = 1 })
