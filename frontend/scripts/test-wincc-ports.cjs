// 在 frontend 运行 node scripts/test-wincc-ports.cjs。设备触点的位置和管线拐法（public/wincc-app/ports.js）。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const read = f => fs.readFileSync(__dirname + '/../public/wincc-app/' + f, 'utf8')
const box = vm.createContext({ console })
vm.runInContext(read('draw.js') + '\n' + read('ports.js') + '\nthis.D = DRAW; this.P = PORTS', box)
const { D, P } = box
const folds = pts => pts.some((c, i) => i > 1 && [0, 1].some(k => Math.abs(pts[i - 2][k] - c[k]) < 0.01 && Math.abs(pts[i - 1][k] - c[k]) < 0.01 && (pts[i - 1][1 - k] - pts[i - 2][1 - k]) * (c[1 - k] - pts[i - 1][1 - k]) < 0))
const js = v => JSON.parse(JSON.stringify(v))
const straight = pts => pts.every((p, i) => !i || Math.abs(p[0] - pts[i - 1][0]) < 0.03 || Math.abs(p[1] - pts[i - 1][1]) < 0.03)

// 每种自带图形都定过触点（或定为不接管线），部件库文件里的也是；点不出外框
const lib = JSON.parse(fs.readFileSync(__dirname + '/../../scripts/wincc-parts/selection.wincc-part.json', 'utf8')).parts
const all = [...js(D.TYPES).map(k => [k, ...D.size(k)]), ...lib.map(p => ['part_' + p.uid, p.def.w, p.def.h])]
for (const [type, w, h] of all) {
  assert.ok(P.has(type), type + ' 没有定触点：在 ports.js 加一行')
  for (const k of [1, 0.5, 3]) for (const [x, y, d] of P.of({ type, w: w * k, h: h * k })) {
    assert.ok(x >= -0.01 && x <= w * k + 0.01 && y >= -0.01 && y <= h * k + 0.01, type)
    assert.ok('tblr'.includes(d), type)
  }
}
assert.equal(P.has('part_zzzzzzzzzzzz'), false)

// 翻转、旋转：位置和朝向一起变
const v = { type: 'valve', x: 100, y: 100, w: 50, h: 50 }
const at = o => js(P.place(o, P.of(o))).map(q => q.slice(0, 3))
assert.deepEqual(at(v), [[100, 131.5, 'l'], [150, 131.5, 'r']])
assert.deepEqual(at({ ...v, rot: 90 }), [[118.5, 100, 't'], [118.5, 150, 'b']])
assert.deepEqual(at({ ...v, flip: true })[0], [150, 131.5, 'r'])
// 矿仓接了反转信号：两边的落料口都能接
assert.equal(P.of({ type: 'orebin', w: 360, h: 260, drop: 25, bind: { back: 1 } }).filter(p => p[2] === 't').length, 2)

// 第四项能在设备挪了以后找回同一个触点
const belt = { type: 'conveyor', x: 10, y: 20, w: 150, h: 148 }, low = P.place(belt, P.of(belt)).find(q => Math.abs(q[0] - 47.49) < 0.006 && q[2] === 'b')
assert.deepEqual(js(P.place({ ...belt, x: 20 }, [low[3]])[0].slice(0, 2)), [57.49, low[1]])
for (const x of [10, 20, 30]) assert.ok(at({ ...belt, x }).some(q => q[0] === x + 112.51 && q[1] === 56.51), '触点不能挪一下就没了')
const drop = { type: 'orebin', x: 0, y: 0, w: 360, h: 260, drop: 49.9, bind: { back: 1 } }
assert.equal(P.place(drop, P.of(drop)).filter(p => p[2] === 't').length, 2)

// 画线接触点：不歪
const to = [200, 205, 'l']
assert.deepEqual(js(P.join([[100, 100], [100, 200]], to)), [[100, 100], [100, 205], [200, 205]]) // 上一个拐点跟着挪
assert.deepEqual(js(P.join([[100, 200]], to, true)), [[100, 200], [150, 200], [150, 205], [200, 205]]) // 起点接在设备上：走小台阶
assert.deepEqual(js(P.join([[100, 200]], to, false)), [[100, 205], [200, 205]])
assert.deepEqual(js(P.join([[100, 50]], to, true)), [[100, 50], [100, 205], [200, 205]]) // 差得多：拐直角
// 拖一头
assert.deepEqual(js(P.pull([[0, 0], [0, 100]], [100, 100], to)), [[0, 0], [0, 205], [200, 205]])
assert.deepEqual(js(P.pull([[0, 100]], [100, 100], [130, 140])), [[0, 100], [130, 100]])
assert.deepEqual(js(P.pull([[0, 0]], [30, 40], [50, 50])), [[0, 0], [50, 50]]) // 本来就斜的照旧
assert.deepEqual(js(P.pull([[0, 0], [100, 0], [100, 100]], [200, 100], [50, 0])), [[0, 0], [50, 0]]) // 不原路折返
// 随便怎么接都横平竖直、不折返、两头不动
let seed = 7; const rnd = n => (seed = seed * 16807 % 2147483647) % n
for (let i = 0; i < 20000; i++) {
  const pts = [[rnd(40) * 10, rnd(40) * 10 + 0.37]]
  for (let n = rnd(4), h = rnd(2); n > 0; n--, h = !h) { const q = [...pts.at(-1)]; q[h ? 0 : 1] += (1 + rnd(9)) * (rnd(2) ? 10 : -10); pts.push(q) }
  const end = [rnd(40000) / 100, rnd(40000) / 100, 'tblr'[rnd(4)]]
  const a = js(P.join(pts, end, true)); assert.ok(straight(a) && !folds(a), JSON.stringify([pts, end, a])); assert.deepEqual(a[0], pts[0]); assert.deepEqual(a.at(-1), end.slice(0, 2))
  if (pts.length > 1) for (const e of [end, end.slice(0, 2)]) { const b = js(P.pull(pts.slice(0, -1), pts.at(-1), e)); assert.ok(straight(b) && !folds(b), JSON.stringify([pts, e, b])); assert.deepEqual(b[0], pts[0]); if (e[2]) assert.deepEqual(b.at(-1), end.slice(0, 2)) }
}
// 设备挪了管线跟着：拐点跟着挪，直线中间走台阶，挪回去恢复原样
const t = (pts, a, b) => { const was = js(pts), out = js(P.trail(pts, a, b)); assert.deepEqual(js(pts), was, '不能改传进来的点'); return out }, O = [0, 0]
assert.deepEqual(t([[0, 0], [50, 0], [50, 100], [100, 100]], O, [30, 20]), [[0, 0], [50, 0], [50, 120], [130, 120]])
assert.deepEqual(t([[0, 0], [100, 0]], O, [0, 40]), [[0, 0], [50, 0], [50, 40], [100, 40]])
assert.deepEqual(t([[0, 0], [50, 0], [50, 40], [100, 40]], O, [0, -40]), [[0, 0], [100, 0]])
assert.deepEqual(t([[0, 0], [100, 0]], O, [-30, 0]), [[0, 0], [70, 0]])
assert.deepEqual(t([[0, 0], [100, 0]], [10, 20], [10, 20]), [[10, 20], [110, 20]])
assert.deepEqual(t([[0, 0], [30, 50]], O, [10, 0]), [[0, 0], [40, 50]]) // 斜线
assert.deepEqual(t([[100, 163], [200, 263]], [0, -63], [0, -100]), [[100, 100], [200, 163]])
assert.deepEqual(t([[0, 0], [100, 0]], O, [-100, 0]), [[0, 0], [0, 0]]) // 两头挪到一起
assert.deepEqual(t([[0, 0], [50, 0], [100, 0]], O, O), [[0, 0], [50, 0], [100, 0]]) // 没挪：一个点都不动
for (let i = 0; i < 20000; i++) {
  let pts = [[rnd(40) * 10 + 0.5, rnd(40) * 10 + 0.37]]
  for (let n = 1 + rnd(4), h = rnd(2); n > 0; n--, h = !h) { const q = [...pts.at(-1)]; q[h ? 0 : 1] += (1 + rnd(9)) * (rnd(2) ? 10 : -10); pts.push(q) }
  for (let k = 0; k < 6; k++) {
    const a = rnd(2) ? [rnd(20) * 10 - 100, rnd(20) * 10 - 100] : O, b = [rnd(20) * 10 - 100, rnd(20) * 10 - 100], want = [[pts[0][0] + a[0], pts[0][1] + a[1]], [pts.at(-1)[0] + b[0], pts.at(-1)[1] + b[1]]]
    if (Math.hypot(want[0][0] - want[1][0], want[0][1] - want[1][1]) < 1) continue
    const r = t(pts, a, b); assert.ok(straight(r) && !folds(r), JSON.stringify([pts, a, b, r]))
    assert.ok([0, 1].every(j => Math.abs(r[0][j] - want[0][j]) < 0.02 && Math.abs(r.at(-1)[j] - want[1][j]) < 0.02), JSON.stringify([pts, a, b, r])); assert.ok(r.length <= Math.max(pts.length, 4) + 2); pts = r
  }
  assert.ok(pts.length <= 12)
}
console.log('触点测试通过：' + all.length + ' 种图形')

// ---- 管线接管线 ----
const host = [[0, 0], [100, 0], [100, 100]], ten = n => Math.round(n / 10) * 10, land = (x, y, from, far = 8) => js(P.land(host, x, y, far, from, ten))?.filter((_, i) => i !== 3)
assert.deepEqual(land(43, 5, [200, 50]), [40, 0, 'b', true]) // 落在中心线上、网格上，从下面接进来
assert.deepEqual(land(43, 5, [47, 50]), [47, 0, 'b', true]) // 和上一个点对齐：支管是直的
assert.deepEqual(land(3, 4, [0, 50]), [0, 0, 'b', false]) // 先接两头
assert.deepEqual(land(104, 52, [200, 48]), [100, 48, 'r', true])
assert.equal(P.land(host, 50, 20, 8, null, ten), null)
assert.equal(P.land([[0, 0], [100, 100]], 50, 52, 8, null, ten), null) // 斜段中间不接
assert.deepEqual(js(P.tee([[200, 8]], [40, 0, 'b'])), [[200, 8], [40, 8], [40, 0]]) // 离得再近也垂直接入
assert.deepEqual(js(P.tee([[40, 80]], [40, 0, 'b'])), [[40, 80], [40, 0]])
assert.deepEqual(js(P.meet([[100, 100]], [100, 200], [200, 110, 't', 0, true])), [[100, 100], [200, 100], [200, 110]]) // 不贴着主管走
assert.deepEqual(js(P.leave([[40, 0], [90, 0], [90, 60]], 1)), [[40, 0], [40, 30], [90, 30], [90, 60]]) // 不贴着主管走
assert.deepEqual(js(P.leave([[40, 0], [40, 60], [90, 60]], 1)), [[40, 0], [40, 60], [90, 60]])
const ride = (now, q, was = host) => js(P.ride(was, now, q))
assert.deepEqual(ride([[10, 20], [110, 20], [110, 120]], [40, 0]), [40, 20]) // 整条平移：支管在主管上滑，还是直的
assert.deepEqual(js(P.slid(host, [[10, 20], [110, 20], [110, 120]])), [10, 20]); assert.equal(P.slid(host, [[0, 30], [100, 30], [100, 100]]), null)
assert.deepEqual(ride([[0, 30], [100, 30], [100, 100]], [40, 0]), [40, 30]) // 只垂直挪
assert.deepEqual(ride([[0, 0], [20, 0], [20, 100]], [40, 0]), [20, 0]) // 那段短了：到它的端点
assert.deepEqual(ride([[-30, 0], [100, 0], [100, 100]], [0, 0]), [-30, 0]) // 两头跟两头
assert.deepEqual(ride([[0, 0], [50, 0], [50, 40], [100, 40]], [70, 0], [[0, 0], [100, 0]]), [70, 40]) // 中间多了台阶
assert.deepEqual(ride([[0, 0], [50, 0], [50, 40], [100, 40]], [30, 0], [[0, 0], [100, 0]]), [30, 0])
assert.deepEqual(ride([[0, 0], [100, 0]], [70, 40], [[0, 0], [50, 0], [50, 40], [100, 40]]), [70, 0]) // 台阶没了
const u = [[0, 0], [100, 0], [100, 50], [0, 50]]; assert.deepEqual(ride([[60, 0], [100, 0], [100, 50], [0, 50]], [20, 0], u), [60, 0]) // U 形：不跳到另一条边
for (let i = 0; i < 20000; i++) { // 主管随便变，接头总在它的中心线上
  let pts = [[rnd(40) * 10 + 0.5, rnd(40) * 10 + 0.37]]
  for (let n = 1 + rnd(4), h = rnd(2); n > 0; n--, h = !h) { const q = [...pts.at(-1)]; q[h ? 0 : 1] += (1 + rnd(9)) * (rnd(2) ? 10 : -10); pts.push(q) }
  const s = rnd(pts.length - 1), f = rnd(101) / 100, q = [0, 1].map(k => Math.round((pts[s][k] + (pts[s + 1][k] - pts[s][k]) * f) * 100) / 100)
  const now = js(P.trail(pts, [rnd(20) * 10 - 100, rnd(20) * 10 - 100], rnd(2) ? O : [rnd(20) * 10 - 100, rnd(20) * 10 - 100]))
  assert.ok(P.on(pts, q)); const r = js(P.ride(pts, now, q)); assert.ok(P.on(now, r), JSON.stringify([pts, now, q, r]))
  const from = [rnd(400), rnd(400)], l = js(P.land(pts, q[0] + 3, q[1] - 4, 8, from, ten)); if (l) { assert.ok(P.on(pts, l), JSON.stringify([pts, q, l])); const b = js(P.tee([from], l)); assert.ok(straight(b) && !folds(b)); assert.deepEqual(b.at(-1), l.slice(0, 2)) }
}
console.log('管线接管线测试通过')
