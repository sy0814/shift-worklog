'use strict';
/* ===== 设备触点：管线接在设备的哪些位置 =====
   每种图形按自己的样子定：点落在看得见的外形上，不是外框上；用途写在每行后面。
   一个点 = [x, y, 朝向]，朝向 t / b / l / r = 管线从上 / 下 / 左 / 右接过来，只用来决定直角怎么拐。
   只在编辑时用来吸附，不存进画面数据：吸上以后管线仍只有 pts，旧画面、旧页面不受影响。一个触点可以接好几条管线。
   加了新图形在这里加一行；没写的（自己加的部件）由 screen.js 照画出来的样子找。 */
const PORTS = (() => {
  const mill = (w, h) => [[0, h * .43, 'l'], [w * .07, h * .351, 't'], [w, h * .43, 'r'], [w * .93, h * .351, 't']]; // 两头的中空轴：给矿、排矿，上面加水加球
  const T = {
    pump: (w, h) => [[w * .3, 0, 't'], [w * .26 - Math.min(w * .24, h * .3), h * .58, 'l'], [w * .505, h * .55, 't']], // 出口、吸入口、轴封水
    subpump: (w, h) => [[0, h * .06, 'l'], [w * .3, h * .42, 't'], [w * .9, h * .42, 't'], [0, h * .6, 'l'], [w, h * .6, 'r'], [0, h * .85, 'l'], [w, h * .85, 'r']], // 出口、坑口来料、坑壁来料
    pumppit: (w, h) => [...[.06, .5, .94].map(x => [w * x, 0, 't']), ...[.35, .8].flatMap(y => [[0, h * y, 'l'], [w, h * y, 'r']])], // 坑口来料、坑壁来料
    pitpump: (w, h) => [[w * .14, 0, 't']], // 出口
    ballmill: mill, sagmill: mill,
    crusher: (w, h) => [...[.25, .5, .75].map(x => [w * x, 0, 't']), [w * .17, h * .15, 'l'], [w * .83, h * .15, 'r'], ...[.3, .5, .7].map(x => [w * x, h * .96, 'b'])], // 进料、收尘、排料
    vscreen: (w, h) => [...[.1, .3, .7, .9].map(x => [w * x, h * (.12 + .28 * x), 't']), [0, h * .27, 'l'], [w, h * .55, 'r'], ...[.3, .5, .7].map(x => [w * x, h * (.42 + .28 * x), 'b'])], // 给料、喷水、筛上、筛下
    feeder: (w, h) => [...[.5, .7, .9].map(x => [w * x, h * (.3 - .24 * (x - .3) / .66), 't']), [w * .96, h * .24, 'r'], [w * .04, h * .62, 'l'], [w * .25, h * .675, 'b']], // 来料、排料、篦条下的细料
    apronfeeder: (w, h) => { const q = h * .15, k = q * Math.hypot(1, .4 * h / w), y = x => h * (.24 + .4 * x); return [[w * .05, 0, 't'], ...[.25, .5, .75].map(x => [w * x, y(x) - k, 't']), [w * .1 - q, h * .28, 'l'], [w * .9 + q, h * .6, 'r'], [w * .9, h * .6 + q, 'b'], [w * .5, y(.5) + k, 'b']]; }, // 受料口、来料、头尾、排料、漏料
    conveyor: (w, h) => { const r = Math.min(h * .22, w * .22), t = Math.max(1.5, 4 * r / 13.2), y = h / 2, e = r + t / 2; return [[0, y, 'l'], [w, y, 'r'], ...[e, w * .25, w * .5, w * .75, w - e].map(x => [x, y - e, 't']), [e, y + e, 'b'], [w - e, y + e, 'b']]; }, // 受料、头尾卸料
    cyclone: (w, h) => [[w * .5, 0, 't'], [0, h * .23, 'l'], [w * .5, h, 'b']], // 溢流、给矿、底流
    cyclonepack: (w, h) => [[w * .5, h * .03, 't'], [0, h * .785, 'l'], [w, h * .785, 'r'], [w * .25, h * .975, 'b'], [w * .5, h, 'b'], [w * .78, h * .975, 'b']], // 压力表、溢流（两侧）、底流、中间进矿
    flotation: (w, h) => [[w * .2, h * .3, 't'], [w * .8, h * .3, 't'], [0, h * .36, 'l'], [w, h * .36, 'r'], [0, h * .6, 'l'], [w, h * .6, 'r'], [w * .3, h * .94, 'b'], [w * .5, h * .94, 'b'], [w * .7, h * .94, 'b']], // 加药加气、泡沫、给矿排矿、放空
    flotbox: (w, h) => [[w * .2, h * .34, 't'], [w * .8, h * .34, 't'], [0, h * .39, 'l'], [w, h * .39, 'r'], [0, h * .75, 'l'], [w, h * .75, 'r'], [w * .25, h * .97, 'b'], [w * .5, h * .97, 'b'], [w * .75, h * .97, 'b']],
    flottank: (w, h) => [[w * .67, h * .25, 't'], [w * .85, h * .25, 't'], [0, h * .38, 'l'], [w, h * .38, 'r'], [w * .13, h * .7, 'l'], [w * .87, h * .7, 'r'], [w * .13, h * .88, 'l'], [w * .87, h * .88, 'r'], [w * .5, h * .98, 'b']], // 加药加气、泡沫槽、给矿排矿、放空
    mixer: (w, h) => [[w * .15, h * .24, 't'], [w * .85, h * .24, 't'], [0, h * .34, 'l'], [w, h * .34, 'r'], [0, h * .75, 'l'], [w, h * .75, 'r'], [w * .5, h * .92, 'b']], // 进料加药、溢流、出料
    thickener: (w, h) => [...[.2, .4, .6, .8].map(x => [w * x, h * .28, 't']), [0, h * .36, 'l'], [w, h * .36, 'r'], [w * .5, h, 'b']], // 给矿、絮凝剂、溢流、底流
    tank: (w, h) => [[w * .25, h * .045, 't'], [w * .5, h * .02, 't'], [w * .75, h * .045, 't'], ...[.25, .5, .82].flatMap(y => [[0, h * y, 'l'], [w, h * y, 'r']]), [w * .5, h * .99, 'b']],
    sump: (w, h) => [...[.25, .5, .75].map(x => [w * x, 0, 't']), ...[.3, .8].flatMap(y => [[w * .2 * y, h * y, 'l'], [w * (1 - .2 * y), h * y, 'r']]), ...[.3, .5, .7].map(x => [w * x, h, 'b'])], // 来料、补水、泵吸入
    bin: (w, h) => [...[.25, .5, .75].map(x => [w * x, 0, 't']), [0, h * .3, 'l'], [w, h * .3, 'r'], [w * .5, h, 'b']],
    orebin: (w, h, o) => { const d = o?.drop ?? 25, back = o?.bind?.back != null || o?.wait?.back; return [...(back ? [d, 100 - d] : [d]).map(x => [3 + (w - 6) * x / 100, 0, 't']), [3, h * .45, 'l'], [w - 3, h * .45, 'r'], ...[.1, .3, .5, .7, .9].map(x => [w * x, h * .8, 'b'])]; }, // 落料口（跟着拖；接了反转信号的两边都有）、仓壁、仓底各个出料口
    fan: (w, h) => [[w, h * .16, 'r'], [w * .75, h * .04, 't'], [w * .46 - Math.min(w, h) * .4, h * .48, 'l']], // 出风、进风
    compressor: (w, h) => [[w * .29, h * .1, 't'], [0, h * .69, 'l'], [w * .7, h * .69, 'r'], [w * .56, h * .5, 't'], [w * .35, h * .88, 'b']], // 吸气、出气、排水
    filterpress: (w, h) => [[0, h * .3, 'l'], [0, h * .47, 'l'], [0, h * .65, 'l'], [w, h * .47, 'r'], [w * .045, h * .1, 't'], ...[.25, .47, .75].map(x => [w * x, h * .76, 'b'])], // 进料、滤液、洗水、油缸、卸饼
    valve: (w, h) => [[0, h * .63, 'l'], [w, h * .63, 'r']],
    motorvalve: (w, h) => [[0, h * .725, 'l'], [w, h * .725, 'r']],
    airvalve: (w, h) => [[0, h * .725, 'l'], [w, h * .725, 'r'], [w * .98, h * .4, 'r']], // 最后一个：控制气
    gatevalve: (w, h) => [[0, h * .75, 'l'], [w, h * .75, 'r']],
    flowmeter: (w, h) => [[0, h * .68, 'l'], [w, h * .68, 'r']],
    transmitter: (w, h) => [[w * .5, h, 'b']],
    frame: (w, h) => [.25, .5, .75].flatMap(k => [[w * k, 0, 't'], [w * k, h, 'b'], [0, h * k, 'l'], [w, h * k, 'r']]), // 常用一个框代表一套设备
  };
  /* 部件库自带文件（scripts/wincc-parts）里的部件，照定义里的尺寸写，用时按实际大小缩放。[宽, 高, 点…] */
  const LIB = {
    magnetsep001: [130, 80, [15, 35, 'l'], [115, 35, 'r'], [98, 52, 'b']],
    metaldetect1: [110, 90, [8, 58, 'l'], [102, 58, 'r']], // 皮带从框里穿过
    beltscale001: [130, 80, [0, 14, 'l'], [130, 14, 'r']],
    dustfilter01: [120, 150, [0, 71, 'l'], [101, 4, 't'], [118, 11, 'r'], [110, 40, 'r'], [60, 138, 'b']], // 进风、出风、压缩空气、排灰
    dosingunit01: [130, 130, [26, 24, 't'], [68, 24, 't'], [12, 40, 'l'], [130, 106, 'r'], [30, 92, 'b']], // 加料、溢流、出药、放空
    autosampler1: [110, 110, [11, 100, 'l'], [99, 100, 'r'], [55, 108, 'b']],
    drummagsep01: [160, 120, [0, 46, 'l'], [160, 57, 'r'], [128, 62, 't'], [40, 99.5, 'b'], [80, 105, 'b'], [120, 99.5, 'b']], // 给矿、精矿、冲洗水、尾矿
    hydrostation: [150, 110, [150, 8, 'r'], [8, 75, 'l'], [142, 80, 'r'], [10.5, 50, 't'], [75, 100, 'b']], // 压力油、回油、加油、放油
    dosingcab001: [72, 200, [36, 2, 't'], [2, 140, 'l'], [2, 165, 'l'], [70, 140, 'r'], [70, 165, 'r'], ...[14, 25, 36, 47, 58].map(x => [x, 199, 'b'])], // 来药来水、各路出药
    screwconvey1: [280, 70, [91, 1, 't'], [117, 1, 't'], [143, 1, 't'], [235, 69, 'b']], // 进料、排料
    coolingtower: [196, 160, [2, 64, 'l'], [194, 64, 'r'], [1, 143, 'l'], [195, 143, 'r'], [48, 159, 'b'], [148, 159, 'b']], // 热水进、补水溢流、冷水出
    coolingcell1: [96, 160, [2, 64, 'l'], [94, 64, 'r'], [1, 143, 'l'], [95, 143, 'r'], [48, 159, 'b']],
    diaphragmpmp: [260, 180, [6, 132, 'l'], [16, 96, 't'], [260, 30, 'r'], [84, 2, 't']], // 进料（缓冲罐侧面、上面）、出料、空气包充气
    filterpress2: [320, 180, [12, 2, 't'], [30, 178, 'b'], [12, 80, 'l'], [318, 83, 'r'], ...[130, 176, 222].map(x => [x, 162, 'b'])], // 两根总管、油缸、卸饼
  };
  const lib = o => { const [w, h, ...at] = LIB[o.type.slice(5)]; return at.map(([x, y, d]) => [x * o.w / w, y * o.h / h, d]); }, inLib = type => /^part_/.test(type) && !!LIB[type.slice(5)];
  const NONE = ['motor', 'cyclonering', 'lamp', 'value', 'text', 'button', 'html']; // 不接管线的
  const SIDE = ['t', 'r', 'b', 'l'], same = (a, b) => Math.abs(a - b) < .02 /* 两位小数取整会差 0.01 */, fx = n => Math.round(n * 100) / 100, flat = d => d === 'l' || d === 'r';
  /** 设备自己坐标里的点 → 画面坐标：先左右翻转，再转角度，和 DRAW.item 的画法一样。重合的只留一个。每个点第四项 = 它在设备里的坐标，设备挪了用它重算 */
  function place(o, list) {
    const a = (o.rot || 0) * Math.PI / 180, s = Math.sin(a), c = Math.cos(a), out = [], turn = Math.round((o.rot || 0) / 90);
    for (const own of list) {
      let [x, y, d] = own;
      if (o.flip && o.type !== 'orebin') { x = o.w - x; d = { l: 'r', r: 'l' }[d] || d; }
      x -= o.w / 2; y -= o.h / 2; const p = [fx(o.x + o.w / 2 + x * c - y * s), fx(o.y + o.h / 2 + x * s + y * c), SIDE[(((SIDE.indexOf(d) + turn) % 4) + 4) % 4], own];
      if (!out.some(q => q[0] === p[0] && q[1] === p[1])) out.push(p);
    }
    return out;
  }
  /** 去掉重复的点和原路折返的拐点 */
  function tidy(pts) {
    const out = [], fold = (a, b, c) => [0, 1].some(k => same(a[k], b[k]) && same(b[k], c[k]) && (b[1 - k] - a[1 - k]) * (c[1 - k] - b[1 - k]) < 0);
    for (const p of pts) { while (out.length > 1 && fold(out.at(-2), out.at(-1), p)) out.pop(); if (!out.length || !same(p[0], out.at(-1)[0]) || !same(p[1], out.at(-1)[1])) out.push(p); else if (out.length > 1) out[out.length - 1] = p; }
    return out;
  }
  /** 从外侧接到触点：t 的从上面来，l 的从左边来…… */
  const outside = (p, [x, y, d]) => ({ t: p[1] < y, b: p[1] > y, l: p[0] < x, r: p[0] > x })[d];
  /** 直角拐到触点：最后一段顺着触点的朝向；那样要绕到设备里面或原路折回的，换另一种拐法 */
  function corner(pts, to) {
    const a = pts.at(-1), p = pts.at(-2), opt = [[a[0], to[1]], [to[0], a[1]]]; if (!flat(to[2])) opt.reverse();
    const back = k => p && ((same(p[0], a[0]) && same(k[0], a[0]) && (k[1] - a[1]) * (a[1] - p[1]) < 0) || (same(p[1], a[1]) && same(k[1], a[1]) && (k[0] - a[0]) * (a[0] - p[0]) < 0));
    const k = opt.find((k, i) => !back(k) && (i || outside(k, to))) || opt.find(k => !back(k)) || opt[0]; return tidy([...pts, k, [to[0], to[1]]]);
  }
  /** 画线时接到触点 to = [x, y, 朝向]：线必须横平竖直。只差一点的挪上一个拐点；挪不动的（起点已接在设备上）中间走一个小台阶；差得多的拐直角。
      fixed = 起点不能挪 */
  function join(pts, to, fixed) {
    const a = pts.at(-1), p = pts.at(-2), end = [to[0], to[1]], dx = Math.abs(a[0] - to[0]), dy = Math.abs(a[1] - to[1]);
    if (dx < .01 || dy < .01) return tidy([...pts, end]);
    if (Math.min(dx, dy) > 15) return corner(pts, to);
    const k = dx > dy ? 1 : 0; // 要对齐的是哪个坐标：横着接的对齐 y
    if (p ? same(p[1 - k], a[1 - k]) : !fixed) { const m = [...a]; m[k] = to[k]; return tidy([...pts.slice(0, -1), m, end]); }
    const mid = Math.round((a[1 - k] + to[1 - k]) / 20) * 10, m1 = [...a], m2 = [...end]; m1[1 - k] = m2[1 - k] = mid; return tidy([...pts, m1, m2, end]);
  }
  /** 拖管线的一头：rest = 其余的点（拖的那头在最后，不含它），old = 它原来的位置，to = [x, y, 朝向]（没吸上的没有朝向）。本来就是斜线的不拉直 */
  function pull(rest, old, to) {
    const n = rest.at(-1), p = rest.at(-2), end = [to[0], to[1]], h = same(n[1], old[1]), v = same(n[0], old[0]);
    if (!h && !v) return tidy([...rest, end]);
    const k = h ? 1 : 0; // 最后一段横着：拐点跟着上下挪
    if (to[2] && flat(to[2]) !== h && Math.abs(to[k] - n[k]) >= 20) { const c = [...end]; c[k] = n[k]; if (outside(c, to)) return tidy([...rest, c, end]); }
    if (p && same(p[1 - k], n[1 - k])) { const m = [...n]; m[k] = to[k]; return tidy([...rest.slice(0, -1), m, end]); }
    if (to[2]) return join(rest, to, true);
    return tidy([...rest, Math.abs(to[0] - n[0]) > Math.abs(to[1] - n[1]) ? [to[0], n[1]] : [n[0], to[1]]]); // 前面没有能挪的拐点：只沿直线伸缩
  }
  /** 管线最后一个点挪 [dx, dy]：最后一段保持原来的方向，拐点跟着挪；没有能挪的拐点就在中间走一个台阶。斜线照旧是斜的 */
  function shift(pts, [dx, dy]) {
    if (!dx && !dy) return [...pts];
    const e = pts.at(-1), n = pts.at(-2), p = pts.at(-3), end = [fx(e[0] + dx), fx(e[1] + dy)], h = same(n[1], e[1]), v = same(n[0], e[0]), rest = pts.slice(0, -1); if (!h && !v) return [...rest, end];
    const k = h ? 1 : 0; if (same(end[k], n[k])) return [...rest, end];
    const m = [...n]; if (p && same(p[1 - k], n[1 - k]) && !same(p[k], n[k])) { m[k] = end[k]; return [...rest.slice(0, -1), m, end]; }
    const m2 = [...end]; m[1 - k] = m2[1 - k] = Math.round((n[1 - k] + end[1 - k]) / 20) * 10; return [...rest, m, m2, end];
  }
  /** 两头接的设备挪了：a、b = 起点、终点各挪多少。两头一样就整条平移 */
  function trail(pts, a, b) {
    if (![...a, ...b].some(Boolean)) return pts.map(p => [...p]);
    const ends = [[pts[0], a], [pts.at(-1), b]].map(([p, d]) => [fx(p[0] + d[0]), fx(p[1] + d[1])]); if (pts.length === 2 && !same(pts[0][0], pts[1][0]) && !same(pts[0][1], pts[1][1])) return ends; // 一条斜线
    if (same(a[0], b[0]) && same(a[1], b[1])) return [ends[0], ...pts.slice(1, -1).map(p => [fx(p[0] + a[0]), fx(p[1] + a[1])]), ends[1]];
    const out = tidy(shift(shift(pts, b).reverse(), a).reverse()), line = (p, q, r) => [0, 1].some(k => same(p[k], q[k]) && same(q[k], r[k])), keep = out.slice(0, 1);
    for (let i = 1; i < out.length; i++) { if (i < out.length - 1 && line(keep.at(-1), out[i], out[i + 1])) continue; keep.push(out[i]); } // 台阶挪平了就去掉多余的点，来回挪不会越积越多
    return [ends[0], ...keep.slice(1, -1), ends[1]]; // 两头准准地落在触点上，差 0.01 下次就认不出来了
  }
  // ---- 管线接管线（三通、汇流、首尾相接）----
  const LINE = .02; // 存两位小数，离中心线这么近就算在线上
  const near1 = (v, a, b) => Math.min(Math.max(a, b), Math.max(Math.min(a, b), v)), dist = (p, q) => Math.hypot(p[0] - q[0], p[1] - q[1]);
  /** 一段管线：k = 1 横的（y 固定）、0 竖的；斜的没有 k */
  const segs = pts => pts.slice(1).map((b, i) => ({ i, a: pts[i], b, k: same(pts[i][1], b[1]) ? 1 : same(pts[i][0], b[0]) ? 0 : null }));
  /** 离 q 最近的点，q 在这一段里的落点 */
  function foot(s, q) { const dx = s.b[0] - s.a[0], dy = s.b[1] - s.a[1], n = dx * dx + dy * dy, t = n ? near1(((q[0] - s.a[0]) * dx + (q[1] - s.a[1]) * dy) / n, 0, 1) : 0; return [s.a[0] + dx * t, s.a[1] + dy * t]; }
  /** q 在不在这条管线的中心线上 */
  const on = (pts, q) => segs(pts).some(s => dist(foot(s, q), q) < LINE);
  /** 鼠标 (x, y) 附近能接到这条管线的哪里：先两头，再横平竖直的中段（斜段中间不接）。far = 多近才吸；from = 支管的上一个点；snap = 取整到网格。
      返回 [x, y, 从哪一侧接进来, 离鼠标多远, 是不是中段] */
  function land(pts, x, y, far, from, snap) {
    const side = (q, k) => !from ? null : k === 1 ? (from[1] > q[1] ? 'b' : 't') : k === 0 ? (from[0] > q[0] ? 'r' : 'l') : Math.abs(from[0] - q[0]) > Math.abs(from[1] - q[1]) ? (from[0] > q[0] ? 'r' : 'l') : from[1] > q[1] ? 'b' : 't';
    const ends = [pts[0], pts.at(-1)].map(q => [...q, side(q), dist(q, [x, y]), false]).filter(q => q[3] <= far).sort((a, b) => a[3] - b[3]); if (ends.length) return ends[0];
    let best = null;
    for (const s of segs(pts)) {
      if (s.k == null) continue; const q = foot(s, [x, y]), d = dist(q, [x, y]); if (d > far || (best && best[3] <= d)) continue;
      const j = 1 - s.k, v = from && Math.abs(from[j] - q[j]) <= far ? from[j] : snap(q[j]); // 和上一个点对齐，支管就是直的；否则落在网格上
      q[j] = v === near1(v, s.a[j], s.b[j]) ? v : fx(q[j]); q[s.k] = s.a[s.k]; best = [q[0], q[1], side(q, s.k), d, true];
    }
    return best;
  }
  /** 支管接到主管：最后一段一定垂直于主管，离得再近也不斜着、不贴着主管走 */
  function tee(pts, to) {
    const a = pts.at(-1), end = [to[0], to[1]], j = flat(to[2]) ? 0 : 1; // 竖着接进来：先把 x 走到位
    const k = [...end]; k[j] = a[j]; return tidy([...pts, ...(same(k[0], a[0]) && same(k[1], a[1]) ? [] : [k]), end]);
  }
  /** 拖管线的一头接到主管（参数同 pull） */
  function meet(rest, old, to) {
    const n = rest.at(-1), h = same(n[1], old[1]), v = same(n[0], old[0]);
    if ((h || v) && !(h && flat(to[2])) && !(v && !flat(to[2]))) return tee(rest, to);
    const r = pull(rest, old, to), a = r.at(-2), b = r.at(-1); return to[4] && (h || v) && a && !same(a[flat(to[2]) ? 1 : 0], b[flat(to[2]) ? 1 : 0]) ? tee(rest, to) : r; // 接中段：最后一段不能贴着主管走
  }
  /** 从主管上起头的支管：接到设备时别贴着主管走，先垂直离开。k = 起点那段主管的方向 */
  function leave(pts, k) {
    if (pts.length !== 3 || k == null) return pts; const [a, b, c] = pts, j = 1 - k; if (!same(a[k], b[k]) || same(a[j], b[j]) || Math.abs(c[k] - a[k]) < 20) return pts;
    const mid = Math.round((a[k] + c[k]) / 20) * 10, m1 = [...a], m2 = [...c]; m1[k] = m2[k] = mid; return [a, m1, m2, c];
  }
  /** 主管从 was 变成 now，原来接在 q 的支管现在该接哪。两头跟两头；中段留在原来那一段上，只垂直于主管挪，那段短到够不着就到它的端点 */
  function ride(was, now, q) {
    for (const i of [0, -1]) if (dist(was.at(i), q) < LINE) return [...now.at(i)];
    const s = segs(was).filter(s => dist(foot(s, q), q) < LINE)[0], list = segs(now); if (!s) return null;
    const to = n => { const p = s.k != null && n.k === s.k ? [0, 1].map(i => i === s.k ? n.a[i] : near1(q[i], n.a[i], n.b[i])) : foot(n, q); return p.map(fx); };
    const kept = now.length === was.length && list[s.i].k === s.k ? list[s.i] : null; if (kept) return to(kept);
    const along = list.filter(n => s.k != null && n.k === s.k).map(to), pool = along.length ? along : list.map(to), gap = p => s.k == null ? 0 : Math.abs(p[1 - s.k] - q[1 - s.k]); // 先看够不够得着，再看远近
    return pool.sort((a, b) => gap(a) - gap(b) || dist(a, q) - dist(b, q))[0];
  }
  /** 整条平移了多少；形状变了 = null */
  function slid(was, now) { const d = [0, 1].map(k => now[0][k] - was[0][k]); return was.length === now.length && was.every((p, i) => [0, 1].every(k => Math.abs(now[i][k] - p[k] - d[k]) < LINE)) ? d : null; }
  /** 接在 q 的是主管中段时，那一段的方向；两头或不在线上 = undefined */
  const way = (pts, q) => [pts[0], pts.at(-1)].some(p => dist(p, q) < LINE) ? undefined : segs(pts).find(s => dist(foot(s, q), q) < LINE)?.k;
  return { on, land, tee, meet, leave, ride, slid, way, has: type => !!T[type] || inLib(type) || NONE.includes(type), of: o => inLib(o.type) ? lib(o) : T[o.type]?.(o.w, o.h, o) || [], place, join, pull, trail };
})();
