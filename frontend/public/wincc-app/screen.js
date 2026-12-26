'use strict';
/* ===== 工艺流程图：看 + 编辑 =====
   画面数据：{w, h, items:[{id,type,x,y,w,h,rot,flip,size,label_zh/sr/en, bind:{run,on,inv,fault,invF,value,level,min,max}}],
              pipes:[{id,pts:[[x,y]…],medium,thick,bind:{run,on,inv}}]} */
(() => {
  const A = APP, { h, t } = A, NS = 'http://www.w3.org/2000/svg', SNAP = 10;
  const MEDIA = ['slurry', 'water', 'air', 'reagent', 'solid'];
  let list = null, cur = null; // 所有画面；正在看的
  const label = it => it['label_' + A.code()] || it.label_zh || it.label_en || it.label_sr || '';
  const newId = () => Math.random().toString(36).slice(2, 9);

  /** 画面数据只认这些字段、数字必须是数字，按白名单重建：从服务器、文件、离线快照来的都先过一遍（会拼进 SVG） */
  function clean(d) {
    const num = (v, def, lo = -20000, hi = 20000) => typeof v === 'number' && Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : def;
    const used = new Set(), id = v => { let k = typeof v === 'string' && /^[\w-]{1,40}$/.test(v) ? v : newId(); while (used.has(k)) k = newId(); used.add(k); return k; };
    const bind = b => { const o = {}; for (const k of ['run', 'fault', 'value', 'level']) if (Number.isInteger(b?.[k])) o[k] = b[k]; for (const k of ['on', 'min', 'max']) if (Number.isFinite(b?.[k])) o[k] = b[k]; for (const k of ['inv', 'invF']) if (b?.[k] === true) o[k] = true; return o; };
    const arr = a => Array.isArray(a) ? a.filter(x => x && typeof x === 'object') : [];
    return { w: num(d?.w, 1500, 300, 6000), h: num(d?.h, 800, 200, 6000),
      items: arr(d?.items).filter(i => DRAW.TYPES.includes(i.type)).map(i => { const [w, hh] = DRAW.size(i.type), o = { id: id(i.id), type: i.type, x: num(i.x, 0), y: num(i.y, 0), w: num(i.w, w, 20, 3000), h: num(i.h, hh, 20, 3000), bind: bind(i.bind) }; for (const c of ['zh', 'sr', 'en']) if (typeof i['label_' + c] === 'string') o['label_' + c] = i['label_' + c].slice(0, 80); if (num(i.rot)) o.rot = num(i.rot, 0, -360, 360); if (num(i.size)) o.size = num(i.size, 13, 8, 80); if (i.flip === true) o.flip = true; return o; }),
      pipes: arr(d?.pipes).map(p => ({ id: id(p.id), pts: arr(p.pts).filter(q => Array.isArray(q) && q.length === 2 && q.every(Number.isFinite)).map(q => [num(q[0]), num(q[1])]), medium: MEDIA.includes(p.medium) ? p.medium : 'slurry', thick: num(p.thick, 8, 2, 40), bind: bind(p.bind) })).filter(p => p.pts.length > 1) };
  }

  /** 一台设备 / 一条管线现在的状态。断线或质量不好 = na，不沿用旧值装作在运行 */
  function stateOf(it) {
    const b = it.bind || {}, bad = id => id != null && !A.now(id).fresh;
    const on = (id, lim, inv) => (A.now(id).v > (A.byId.get(id).kind === 'bool' ? .5 : lim ?? .5)) !== !!inv;
    let state = 'free';
    if (b.fault != null && !bad(b.fault) && on(b.fault, .5, b.invF)) state = 'fault';
    else if ((b.run != null && bad(b.run)) || (b.fault != null && bad(b.fault))) state = 'na'; // 故障信号收不到，也不能说它运行正常
    else if (b.run != null) state = on(b.run, b.on, b.inv) ? 'run' : 'stop';
    const out = { state, level: null, text: '', flag: state === 'fault' ? '!' : '' };
    if (b.level != null) { if (bad(b.level)) { out.noLevel = true; out.flag ||= '?'; } /* 不知道液位 ≠ 空的 */ else { const lo = b.min ?? 0, hi = b.max ?? 100; out.level = hi > lo ? (A.now(b.level).v - lo) / (hi - lo) : 0; } }
    if (b.value != null) { const n = A.now(b.value); out.text = n.fresh ? A.fmt(n.v, n.p) : '—'; out.noValue = !n.fresh; out.alarm = n.over; }
    return out;
  }

  function sampleData() {
    const it = (type, x, y, zh, sr, en, more = {}) => { const [w, hh] = DRAW.size(type); return { id: newId(), type, x, y, w, h: hh, label_zh: zh, label_sr: sr, label_en: en, bind: {}, ...more }; };
    const pp = (medium, ...pts) => ({ id: newId(), pts, medium, thick: 8, bind: {} });
    return { w: 1500, h: 800, items: [
      it('frame', 20, 20, '磨矿', 'Mlevenje', 'Grinding', { w: 760, h: 740 }), it('frame', 800, 20, '浮选和脱水', 'Flotacija i odvodnjavanje', 'Flotation and dewatering', { w: 680, h: 740 }),
      it('bin', 60, 80, '料仓', 'Bunker', 'Ore bin'), it('conveyor', 60, 270, '给料皮带', 'Transporter', 'Feed conveyor'), it('sagmill', 330, 240, '半自磨机', 'SAG mlin', 'SAG mill'), it('sump', 545, 420, '泵池', 'Pumpni sanduk', 'Sump'), it('pump', 555, 590, '渣浆泵', 'Muljna pumpa', 'Slurry pump'), it('cyclone', 670, 90, '旋流器', 'Hidrociklon', 'Cyclone'), it('ballmill', 270, 490, '球磨机', 'Kuglični mlin', 'Ball mill'),
      it('mixer', 840, 90, '搅拌槽', 'Mešalica', 'Conditioner'), it('flotation', 1030, 110, '浮选槽 1', 'Ćelija 1', 'Cell 1'), it('flotation', 1220, 110, '浮选槽 2', 'Ćelija 2', 'Cell 2'), it('thickener', 1090, 390, '浓密机', 'Zgušnjivač', 'Thickener'), it('filterpress', 850, 590, '压滤机', 'Filter presa', 'Filter press'), it('fan', 850, 400, '风机', 'Ventilator', 'Blower'),
      it('value', 60, 440, '给矿量', 'Ulaz rude', 'Feed rate'), it('value', 1330, 340, '底流浓度', 'Gustina', 'Underflow density'),
    ], pipes: [pp('solid', [110, 210], [110, 272]), pp('solid', [280, 290], [340, 290]), pp('slurry', [490, 290], [595, 290], [595, 420]), pp('slurry', [555, 460], [520, 460], [520, 630], [570, 630]), pp('slurry', [582, 592], [582, 582], [660, 582], [660, 120], [675, 120]), pp('slurry', [705, 90], [705, 60], [890, 60], [890, 95]), pp('slurry', [705, 220], [705, 560], [470, 560], [470, 545]), pp('slurry', [940, 180], [1030, 180]), pp('slurry', [1180, 180], [1220, 180]), pp('slurry', [1295, 225], [1295, 330], [1210, 330], [1210, 395]), pp('slurry', [1210, 500], [1210, 640], [1070, 640]), pp('air', [935, 420], [1000, 420], [1000, 260], [1105, 260], [1105, 225])] };
  }

  async function load(here) { const got = A.offline ? A.offline.screens : await A.call('/screens'); if (!here()) return; list = got.map(s => ({ ...s, data: clean(s.data) })); list.sort((a, b) => a.sort - b.sort || a.id - b.id); if (!list.some(s => s.id === cur)) cur = list[0]?.id ?? null; }

  A.pages.flow = async (v, _, here) => {
    v.className = 'flush'; if (!list || !A.offline) await load(here);
    if (!here()) return;
    if (!list.length) { v.className = ''; v.append(h('div', { class: 'empty' }, t('noScreens'), A.meta.can_edit && h('div', { class: 'row' }, h('button', { class: 'primary', onclick: () => create(sampleData()) }, t('sample')), h('button', { onclick: () => create({ w: 1500, h: 800, items: [], pipes: [] }) }, t('newScreen'))))); return; }
    view(v);
  };
  async function create(data) {
    const s = { name_zh: '', name_sr: '', name_en: '' }; if (!await askName(s)) return;
    const r = await A.call('/screens', { method: 'POST', body: { ...s, sort: (list?.length || 0) + 1, data } }).catch(A.fail); if (r) { cur = r.id; await A.go('flow'); }
  }
  function askName(s) {
    return new Promise(res => {
      let ok = false; const f = h('div', { class: 'form' }, ['zh', 'sr', 'en'].map((c, i) => [h('label', { htmlFor: 'n' + c }, t(['nZh', 'nSr', 'nEn'][i])), h('input', { id: 'n' + c, maxLength: 80, value: s['name_' + c] || '', oninput: e => { s['name_' + c] = e.target.value.trim(); } })]).flat());
      A.dialog(t('newScreen'), f, [[t('cancel'), '', null], [t('ok'), 'primary', () => { if (!s.name_zh && !s.name_sr && !s.name_en) { A.toast(t('needName')); return false; } for (const c of ['zh', 'sr', 'en']) s['name_' + c] ||= s['name_' + A.code()] || s.name_zh || s.name_en || s.name_sr; ok = true; }]]).addEventListener('close', () => res(ok));
    });
  }

  // ---- 画布：平移、缩放（鼠标滚轮 / 两指） ----
  function canvas(data) {
    const svg = document.createElementNS(NS, 'svg'), root = document.createElementNS(NS, 'g'); svg.append(root);
    const c = { svg, root, data, box: null, els: new Map() }, pts = new Map(); let pinch = 0;
    c.fit = () => { c.box = [-20, -20, data.w + 40, data.h + 40]; set(); };
    const set = () => svg.setAttribute('viewBox', c.box.join(' '));
    c.at = e => { const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse()); return [p.x, p.y]; };
    c.zoom = (f, x, y) => { const w = Math.min(data.w * 4, Math.max(120, c.box[2] * f)); f = w / c.box[2]; c.box = [x - (x - c.box[0]) * f, y - (y - c.box[1]) * f, w, c.box[3] * f]; set(); };
    svg.addEventListener('wheel', e => { e.preventDefault(); c.zoom(e.deltaY > 0 ? 1.15 : 1 / 1.15, ...c.at(e)); }, { passive: false });
    c.down = e => { pts.set(e.pointerId, [e.clientX, e.clientY]); c.moved = false; pinch = 0; };
    c.move = e => {
      const p = pts.get(e.pointerId); if (!p) return;
      const k = 1 / svg.getScreenCTM().a, dx = e.clientX - p[0], dy = e.clientY - p[1]; if (!c.moved && Math.hypot(dx, dy) < 5 && pts.size === 1) return;
      if (!c.moved) { c.moved = true; try { svg.setPointerCapture(e.pointerId); } catch { /* 已经松开 */ } }
      pts.set(e.pointerId, [e.clientX, e.clientY]);
      if (pts.size === 2) { const [a, b] = [...pts.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]); if (pinch) c.zoom(pinch / d, ...c.at({ clientX: (a[0] + b[0]) / 2, clientY: (a[1] + b[1]) / 2 })); pinch = d; } else { c.box[0] -= dx * k; c.box[1] -= dy * k; set(); }
    };
    c.up = e => { pts.delete(e.pointerId); pinch = 0; };
    c.draw = () => {
      c.els.clear(); root.replaceChildren();
      const add = (o, cls, html) => { const g = document.createElementNS(NS, 'g'); g.dataset.id = o.id; g.setAttribute('class', cls); g.innerHTML = html; root.append(g); c.els.set(o.id, g); return g; };
      for (const it of data.items.filter(i => i.type === 'frame')) one(it);
      for (const p of data.pipes) add(p, `pipeG ${MEDIA.includes(p.medium) ? p.medium : 'slurry'}`, DRAW.pipe(p) + `<path class="pipeHit" d="${DRAW.pipePath(p.pts)}"/>`).style.setProperty('--t', p.thick || 8);
      for (const it of data.items.filter(i => i.type !== 'frame')) one(it);
      function one(it) { const g = add(it, 'it', `<rect class="hit" width="${it.w}" height="${it.h}" ${it.type === 'frame' ? 'style="pointer-events:none"' : ''}/>` + DRAW.item(it, label(it))); g.setAttribute('transform', `translate(${it.x} ${it.y})`); g.classList.add('t-' + it.type); }
      c.refresh();
    };
    c.refresh = () => { for (const it of data.items) DRAW.apply(c.els.get(it.id), stateOf(it)); for (const p of data.pipes) { const s = stateOf(p).state, g = c.els.get(p.id); for (const k of ['run', 'stop', 'na', 'free']) g.classList.toggle(k, s === k); } };
    c.fit(); return c;
  }

  // ---- 看 ----
  const LEG = [['s_run', '#7ccf8a'], ['s_stop', '#c3ccd5'], ['s_fault', '#f08a8a'], ['s_na', '#e6eaee'], ];
  function view(v) {
    const s = list.find(x => x.id === cur), c = canvas(s.data), stage = h('div', { class: 'stage' }, c.svg);
    const pick = h('select', { 'aria-label': t('flow'), onchange: e => { cur = +e.target.value; A.go('flow'); } }, list.map(x => h('option', { value: x.id, selected: x.id === cur }, A.name(x))));
    const bar = h('div', { class: 'flowBar' }, pick, h('div', { class: 'legend' }, LEG.map(([k, col]) => h('span', {}, h('i', { style: `background:${col};border:1px solid #6c7883` }), t(k)))), h('span', { class: 'grow' }),
      A.meta.can_edit && [h('button', { class: 'hideS', onclick: () => edit(v, s) }, t('edit')), h('button', { class: 'hideS', onclick: () => create({ w: 1500, h: 800, items: [], pipes: [] }) }, t('newScreen'))],
      !A.offline && h('button', { class: 'hideS', onclick: () => saveHtml().catch(A.fail) }, t('saveHtml')), document.fullscreenEnabled && h('button', { onclick: () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen() }, t('full')));
    v.replaceChildren(bar, h('div', { class: 'flowArea' }, stage)); c.draw();
    let info = null, open = null;
    const show = it => {
      open = it; info?.remove(); info = null; if (!it) return;
      const b = it.bind || {}, rows = [['bRun', b.run], ['bFault', b.fault], ['bValue', b.value], ['bLevel', b.level]].filter(r => r[1] != null && A.byId.has(r[1])), st = stateOf(it).state;
      info = h('div', { class: 'info' }, h('div', { class: 'row' }, h('b', { class: 'grow' }, label(it) || t('t_' + it.type)), h('button', { onclick: () => show(null) }, t('close'))),
        h('dl', {}, h('dt', {}, '●'), h('dd', {}, t('s_' + st)), rows.map(([k, id]) => { const n = A.now(id); return [h('dt', {}, t(k)), h('dd', { title: n.p.item_id }, (n.fresh ? A.fmt(n.v, n.p) : '— ' + t('s_na')), h('br'), h('small', { class: 'muted' }, A.name(n.p)))]; }).flat()),
        !A.offline && rows.length > 0 && h('button', { class: 'primary', onclick: () => A.go('trend', rows.map(r => r[1])) }, t('openTrend')));
      stage.append(info);
    };
    c.svg.onpointerdown = c.down; c.svg.onpointermove = c.move; c.svg.onpointercancel = c.up;
    c.svg.onpointerup = e => { const click = !c.moved; c.up(e); if (!click) return; const id = e.target.closest('.it')?.dataset.id, it = s.data.items.find(i => i.id === id); show(it && Object.values(it.bind || {}).some(x => x != null) ? it : null); };
    A.onLive = () => { c.refresh(); if (open) show(open); };
  }
  /** 下载单个 HTML：程序 + 画面 + 此刻的数值，不联网也能看 */
  async function saveHtml() {
    const get = f => fetch(f, { cache: 'no-store' }).then(r => { if (!r.ok) throw Error(f + ' ' + r.status); return r.text(); });
    const [css, ...js] = await Promise.all(['app.css', 'i18n.js', 'draw.js', 'chart.js', 'app.js', 'screen.js', 'pages.js'].map(get)), safe = s => s.replace(/<\/(script)/gi, '<\\/$1').replace(/<!--/g, '<\\!--');
    const data = JSON.stringify({ lang: A.lang, meta: { sources: A.meta.sources }, points: A.points, screens: list, live: A.live, lost: A.lost }).replace(/</g, '\\u003c');
    const page = `<!doctype html><html lang="${A.locale()}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>WinCC</title><style>${css}</style></head><body><header id="bar"><nav id="tabs" role="tablist"></nav><div id="sources"></div></header><p id="notice" hidden></p><main id="view"></main><div id="toast"></div><datalist id="pointList"></datalist><script id="offlineData" type="application/json">${data}<\/script>${js.map(x => `<script>${safe(x)}<\/script>`).join('')}<script>APP.start()<\/script></body></html>`;
    A.download(`WinCC_${A.stamp()}.html`, page, 'text/html');
  }

  // ---- 编辑 ----
  function edit(v, s) {
    const data = structuredClone(s.data), names = { name_zh: s.name_zh, name_sr: s.name_sr, name_en: s.name_en }, c = canvas(data), stage = h('div', { class: 'stage editing' }, c.svg), side = h('div', { class: 'side' });
    let sel = null, drag = null, pipe = null, tap = 0, dirty = false, past = [], future = [];
    const snap = JSON.stringify, over = document.createElementNS(NS, 'g'); let last = snap({ data, names });
    c.svg.append(over);
    const get = () => data.items.find(i => i.id === sel) || data.pipes.find(p => p.id === sel);
    const round = n => Math.round(n / SNAP) * SNAP;
    /** 每改一处调一次：记进撤回、重画 */
    function changed(redraw = true) { const n = snap({ data, names }); if (n === last) return; past.push(last); if (past.length > 100) past.shift(); future = []; last = n; dirty = true; if (redraw) paint(); buttons(); }
    function jump(from, to) { if (!from.length) return; to.push(last); last = from.pop(); const o = JSON.parse(last); for (const k of Object.keys(data)) delete data[k]; Object.assign(data, o.data); Object.assign(names, o.names); dirty = true; if (!get()) sel = null; paint(); props(); buttons(); }
    function paint() { c.draw(); marks(); }
    function marks() {
      const o = get(); if (pipe) { over.innerHTML = `<path class="sel" d="${DRAW.pipePath(pipe)}"/>` + pipe.map(p => `<circle class="handle pt" cx="${p[0]}" cy="${p[1]}" r="5"/>`).join(''); return; }
      over.innerHTML = !o ? '' : o.pts ? o.pts.map((p, i) => `<circle class="handle pt" data-pt="${i}" cx="${p[0]}" cy="${p[1]}" r="7"/>`).join('') : `<rect class="sel" x="${o.x - 4}" y="${o.y - 4}" width="${o.w + 8}" height="${o.h + 8}"/><rect class="handle" data-size="1" x="${o.x + o.w - 2}" y="${o.y + o.h - 2}" width="13" height="13" rx="2"/>`;
    }
    const pick = id => { if (sel === id) return; sel = id; marks(); props(); };

    c.svg.onpointerdown = e => {
      if (e.button) return; const [x, y] = c.at(e);
      if (pipe) { const fast = e.timeStamp - tap < 400; tap = e.timeStamp; addPt(x, y); if (fast && pipe.length > 1) endPipe(true); return; } // 每点一下都重画，浏览器的 dblclick 不一定来，自己算
      const o = get(), d = e.target.dataset;
      if (d.size) drag = { o, size: true, x, y, w: o.w, h: o.h };
      else if (d.pt) drag = { o, pt: +d.pt };
      else { let id = e.target.closest('[data-id]')?.dataset.id; if (!id) { const f = data.items.filter(i => i.type === 'frame' && x > i.x && x < i.x + i.w && y > i.y && y < i.y + 34).at(-1); id = f?.id; } pick(id || null); const n = get(); if (n) drag = n.pts ? { o: n, x, y, all: structuredClone(n.pts) } : { o: n, x, y, ox: n.x, oy: n.y }; else { c.down(e); return; } }
      try { c.svg.setPointerCapture(e.pointerId); } catch { /* 模拟事件没有指针 */ }
    };
    c.svg.onpointermove = e => {
      const [x, y] = c.at(e);
      if (pipe) { if (!pipe.length) return; const p = ortho(pipe.at(-1), x, y); over.firstChild?.setAttribute('d', DRAW.pipePath([...pipe, p])); return; }
      if (!drag) { c.move(e); return; }
      const o = drag.o;
      if (drag.size) { o.w = Math.max(20, round(drag.w + x - drag.x)); o.h = Math.max(20, round(drag.h + y - drag.y)); }
      else if (drag.pt != null) o.pts[drag.pt] = [round(x), round(y)];
      else if (drag.all) { const dx = round(x - drag.x), dy = round(y - drag.y); o.pts = drag.all.map(p => [p[0] + dx, p[1] + dy]); }
      else { o.x = drag.ox + round(x - drag.x); o.y = drag.oy + round(y - drag.y); }
      paint();
    };
    c.svg.onpointerup = c.svg.onpointercancel = e => { if (drag) { drag = null; changed(); props(); } else c.up(e); };
    const ortho = (a, x, y) => Math.abs(x - a[0]) > Math.abs(y - a[1]) ? [round(x), a[1]] : [a[0], round(y)]; // 管线横平竖直
    function addPt(x, y) { const p = pipe.length ? ortho(pipe.at(-1), x, y) : [round(x), round(y)], q = pipe.at(-1); if (!q || q[0] !== p[0] || q[1] !== p[1]) pipe.push(p); marks(); }
    function endPipe(keep) { const p = pipe; pipe = null; pipeBtn.classList.remove('on'); hint.textContent = t('addHint'); if (keep && p.length > 1) { const n = { id: newId(), pts: p, medium: 'slurry', thick: 8, bind: {} }; data.pipes.push(n); sel = n.id; changed(); props(); } else marks(); }
    function add(type) { const [w, hh] = DRAW.size(type), [x, y, bw, bh] = c.box, n = { id: newId(), type, x: round(x + bw / 2 - w / 2), y: round(y + bh / 2 - hh / 2), w, h: hh, bind: {} }; const base = TXT['t_' + type]; if (!['value', 'lamp', 'frame'].includes(type)) [n.label_zh, n.label_sr, n.label_en] = base; while (data.items.some(i => i.x === n.x && i.y === n.y)) { n.x += 20; n.y += 20; } data.items.push(n); sel = n.id; changed(); props(); }
    function remove() { if (!sel) return; data.items = data.items.filter(i => i.id !== sel); data.pipes = data.pipes.filter(i => i.id !== sel); sel = null; changed(); props(); }
    function dup() { const o = structuredClone(get()); o.id = newId(); if (o.pts) { o.pts = o.pts.map(p => [p[0] + 20, p[1] + 20]); data.pipes.push(o); } else { o.x += 20; o.y += 20; data.items.push(o); } sel = o.id; changed(); props(); }
    function order(front) { const a = get().pts ? data.pipes : data.items, i = a.findIndex(x => x.id === sel), [o] = a.splice(i, 1); front ? a.push(o) : a.unshift(o); changed(); }

    // 属性面板
    const field = (k, el) => [h('label', {}, t(k), el)], num = (o, k, def, opt = {}) => A.number(o[k] ?? def, x => { if (x == null) delete o[k]; else o[k] = x; changed(); }, { required: ['w', 'h'].includes(k), ...opt });
    const text = (o, k) => h('input', { value: o[k] || '', maxLength: 80, onchange: e => { o[k] = e.target.value.trim(); changed(); } });
    const check = (o, k, l) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !!o[k], onchange: e => { if (e.target.checked) o[k] = true; else delete o[k]; changed(); } }), t(l));
    const bind = (o, k, l) => field(l, A.picker(o.bind[k], id => { if (id !== o.bind[k]) for (const x of { run: ['on', 'inv'], fault: ['invF'], level: ['min', 'max'] }[k] || []) delete o.bind[x]; if (id == null) delete o.bind[k]; else o.bind[k] = id; /* 换了点，原来的界限不能留着 */ changed(); props(); }, { label: t(l) }));
    function props() {
      const o = get(); if (o) o.bind ||= {};
      const f = (...x) => h('div', { class: 'form' }, x.flat(Infinity));
      if (!o) { side.replaceChildren(h('p', { class: 'muted' }, t('pickOne')), h('h3', {}, t('screenProps')), f(field('nZh', text(names, 'name_zh')), field('nSr', text(names, 'name_sr')), field('nEn', text(names, 'name_en')), field('width', num(data, 'w', 1500, { min: 300, max: 6000 })), field('height', num(data, 'h', 800, { min: 200, max: 6000 }))),
        h('h3', {}, ' '), h('div', { class: 'row' }, h('button', { onclick: exportFile }, t('exportData')), h('button', { onclick: importFile }, t('importData')), h('button', { class: 'danger', onclick: delScreen }, t('del')))); return; }
      const tools = h('div', { class: 'row', style: 'margin-top:14px' }, h('button', { onclick: dup }, t('copy')), h('button', { onclick: () => order(true) }, t('front')), h('button', { onclick: () => order(false) }, t('back')), h('button', { class: 'danger', onclick: remove }, t('del')));
      const runBox = [bind(o, 'run', 'bRun'), o.bind.run != null && [A.byId.get(o.bind.run)?.kind !== 'bool' && field('on', num(o.bind, 'on', .5)), check(o.bind, 'inv', 'inv')]];
      if (o.pts) { side.replaceChildren(h('h3', {}, t('props')), f(field('medium', sel_(MEDIA.map(m => [m, t('m_' + m)]), o.medium, x => { o.medium = x; changed(); })), field('thick', num(o, 'thick', 8, { min: 2, max: 40 })), runBox), tools); return; }
      side.replaceChildren(h('h3', {}, t('t_' + o.type)), f(field('nZh', text(o, 'label_zh')), field('nSr', text(o, 'label_sr')), field('nEn', text(o, 'label_en')),
        DRAW.can(o.type, 'run') && [runBox, bind(o, 'fault', 'bFault'), o.bind.fault != null && check(o.bind, 'invF', 'invF')],
        DRAW.can(o.type, 'level') && [bind(o, 'level', 'bLevel'), o.bind.level != null && h('div', { class: 'two' }, field('lvMin', num(o.bind, 'min', 0)), field('lvMax', num(o.bind, 'max', 100)))],
        !['text', 'frame', 'lamp'].includes(o.type) && bind(o, 'value', 'bValue'),
        h('div', { class: 'two' }, field('width', num(o, 'w', 0, { min: 20, max: 3000 })), field('height', num(o, 'h', 0, { min: 20, max: 3000 })), field('rot', num(o, 'rot', 0, { min: -360, max: 360 })), field('fontSize', num(o, 'size', o.type === 'text' ? 18 : 13, { min: 8, max: 80 }))), !['text', 'frame', 'value'].includes(o.type) && check(o, 'flip', 'flip')), tools);
    }
    const sel_ = (opts, val, fn) => h('select', { onchange: e => fn(e.target.value) }, opts.map(([k, l]) => h('option', { value: k, selected: k === val }, l)));
    const exportFile = () => A.download(`${names.name_en || names.name_zh || 'screen'}.wincc.json`, JSON.stringify({ wincc_screen: 1, ...names, data, tags: Object.fromEntries([...new Set([...data.items, ...data.pipes].flatMap(o => ['run', 'fault', 'value', 'level'].map(k => o.bind?.[k])).filter(x => x != null))].map(id => [id, A.byId.get(id) && [A.byId.get(id).source, A.byId.get(id).item_id]])) }), 'application/json');
    function importFile() { const f = h('input', { type: 'file', accept: '.json', onchange: async () => { try {
      const d = JSON.parse(await f.files[0].text()); if (d.wincc_screen !== 1 || !Array.isArray(d.data?.items) || !Array.isArray(d.data.pipes)) throw 0; d.data = clean(d.data);
      for (const o of [...d.data.items, ...d.data.pipes]) for (const k of ['run', 'fault', 'value', 'level']) if (o.bind?.[k] != null) { const g = d.tags?.[o.bind[k]], p = g && A.points.find(x => x.source === g[0] && x.item_id === g[1]); if (p) o.bind[k] = p.id; else delete o.bind[k]; } // 点按位号重新对上，别的服务器编号不同
      for (const k of Object.keys(data)) delete data[k]; Object.assign(data, d.data); sel = null; changed(); props(); c.fit(); } catch { A.toast(t('badFile'), 5000); } } }); f.click(); }
    async function delScreen() { if (await A.ask(t('delScreen', { x: A.name(names) }), t('del'), true)) try { await A.call('/screens/' + s.id, { method: 'DELETE' }); dirty = false; A.go('flow'); } catch (e) { A.fail(e); } }
    async function save() { saveBtn.disabled = true; const sent = last; try { const r = await A.call('/screens/' + s.id, { method: 'PUT', body: { base_version: s.version, ...names, sort: s.sort, data: JSON.parse(sent).data } }); s.version = r.version; Object.assign(s, JSON.parse(sent).names, { data: JSON.parse(sent).data }); dirty = last !== sent; A.toast(t('saved')); } catch (e) { if (e.status === 409) A.dialog(t('title'), h('p', {}, t('conflict')), [[t('close'), '', null], [t('dlMine'), 'primary', exportFile]]); else A.fail(e); } buttons(); }

    const hint = h('span', { class: 'muted' }, t('addHint')), saveBtn = h('button', { class: 'primary', onclick: save }, t('save')), undoBtn = h('button', { onclick: () => jump(past, future) }, t('undo')), redoBtn = h('button', { onclick: () => jump(future, past) }, t('redo'));
    const pipeBtn = h('button', { class: 'wide', onclick: () => { if (pipe) { endPipe(false); return; } sel = null; props(); pipe = []; marks(); pipeBtn.classList.add('on'); hint.textContent = t('pipeHint'); } }, t('drawPipe'));
    const buttons = () => { saveBtn.disabled = !dirty; undoBtn.disabled = !past.length; redoBtn.disabled = !future.length; };
    const palette = h('div', { class: 'palette' }, pipeBtn, DRAW.TYPES.map(k => { const b = h('button', { onclick: () => add(k) }), [w, hh] = DRAW.size(k); b.innerHTML = `<svg viewBox="-4 -4 ${w + 8} ${hh + 8}">${k === 'text' ? `<text x="${w / 2}" y="${hh}" text-anchor="middle" font-size="34">Aa</text>` : DRAW.shape(k, w, hh)}</svg>`; b.append(t('t_' + k)); return b; }));
    v.replaceChildren(h('div', { class: 'flowBar' }, saveBtn, undoBtn, redoBtn, h('button', { onclick: async () => { A.go('flow'); } }, t('exitEdit')), hint), h('div', { class: 'flowArea' }, palette, stage, side));
    const keys = e => {
      if (e.target.closest?.('input,select,dialog')) return; const o = get(), a = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (e.key === 'Escape') { if (pipe) endPipe(false); else pick(null); } else if (e.key === 'Enter' && pipe) endPipe(true); else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') jump(...(e.shiftKey ? [future, past] : [past, future])); else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') jump(future, past); else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { if (dirty) save(); } else if (o && (e.key === 'Delete' || e.key === 'Backspace')) remove(); else if (o && a) { const m = e.shiftKey ? 1 : SNAP; if (o.pts) o.pts = o.pts.map(p => [p[0] + a[0] * m, p[1] + a[1] * m]); else { o.x += a[0] * m; o.y += a[1] * m; } changed(); } else return; e.preventDefault();
    };
    const unload = e => { if (dirty) e.preventDefault(); };
    addEventListener('keydown', keys); addEventListener('beforeunload', unload);
    A.cleanup = () => { removeEventListener('keydown', keys); removeEventListener('beforeunload', unload); A.isDirty = A.relang = null; };
    const leave = async () => { if (dirty && !await A.ask(t('leaveEdit'), t('discard'), true)) return false; dirty = false; return true; };
    A.leave = leave; A.isDirty = () => dirty; A.onLive = () => { if (!drag) c.refresh(); }; A.relang = () => { paint(); props(); }; // 换语言不能丢掉没保存的修改
    paint(); props(); buttons();
  }
})();
