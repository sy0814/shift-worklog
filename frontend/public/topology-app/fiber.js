'use strict';
/* ===== 总图上连接光缆（用户 2026-12-26） =====
   先选两头（从一个区域拖到另一个区域，或依次点两个），再选配线架、逐芯对端口。
   选好端口 = 每芯一条连线（links）；哪台配线架或端口还不知道 = 只记光缆去向（routes）。
   「一根光缆」= 同两台设备之间的跨区域连线，不另存编号；改接、拆除都先指明是哪一根。 */
const FIB_TYPES = ['ODF', '交换机', '光纤收发器', '视频光端机'];
const FIB_OUT = '\u0002out'; // 区域下拉里的「外部地点」
const fibArea = d => str(d && d['区域']);
const fibShort = name => { const d = dev(name); return d ? [nmEn(d['柜号']), nmEn(shortName(d))].filter(Boolean).join(' ') : nmEn(name); };

/* ---------- 模式：拖、点 ---------- */
function fibToggle(on) { MAP.fib = on ? { from: null } : null; MAP.sel = null; closeDrawer(); const z = [MAP.zoom, MAP.tx, MAP.ty]; buildMapView(); [MAP.zoom, MAP.tx, MAP.ty] = z; vpApply(MAP); }
function fibEsc() {
  const F = MAP.fib; if (!F) return false;
  if (F.drag) { F.drag.dead = true; F.drag = null; fibDraw(); return true; }
  if (F.from) { F.from = null; fibDraw(); return true; } return false;
}
const fibNode = e => { const n = document.elementsFromPoint(e.clientX, e.clientY).map(t => t.closest('#mSvgEl [data-n]')).find(Boolean); /* 提示条可能盖在上面 */ return n ? n.dataset.n : null; };
const fibEnd = id => { const n = MAP.G.nodes.get(id); return !n ? null : n.area ? { area: n.area } : { place: n.label }; };
function fibClick(id) { // 点了一个区域 / 地点
  const F = MAP.fib; if (!F.from) { closeDrawer(); F.from = id; fibDraw(); return; }
  const a = F.from; F.from = null; fibDraw(); if (a !== id) fibDialog({ ends: [fibEnd(a), fibEnd(id)] });
}
function fibGrab(t, e) {
  if (!MAP.fib || e.pointerType === 'touch' || e.button) return null;
  const h = t.closest('.wend'), n = t.closest('[data-n]'), r = $(MAP.wrap).getBoundingClientRect(), at = { x: (e.clientX - r.left - MAP.tx) / MAP.zoom, y: (e.clientY - r.top - MAP.ty) / MAP.zoom };
  if (h) { const p = MAP.G.pairs.find(p => p.id === MAP.sel); return p && { fib: true, at, pair: p, node: h.dataset.end, base: p.other(h.dataset.end) }; }
  return n ? { fib: true, at, base: n.dataset.n } : null;
}
function fibMove(it, dx, dy, e) {
  if (it.dead) return; MAP.fib.drag = it; MAP.fib.from = null; const b = MAP.at.get(it.base), path = $('#mFib .wire-new'); if (!b || !path) return;
  const x = it.at.x + dx, y = it.at.y + dy, [x0, y0] = borderPoint(b, x, y), over = fibNode(e);
  path.setAttribute('d', `M${x0},${y0} L${x},${y}`);
  $$('#mSvgEl [data-n]').forEach(n => { n.classList.toggle('fib-from', n.dataset.n === it.base); n.classList.toggle('fib-to', n.dataset.n === over && over !== it.base); });
}
function fibDrop(it, e) {
  const to = e && !it.dead && fibNode(e); if (MAP.fib) MAP.fib.drag = null; fibDraw(); if (!to || to === it.base) return;
  if (!it.pair) { fibDialog({ ends: [fibEnd(it.base), fibEnd(to)] }); return; }
  if (to !== it.node) fibPick(it.pair, c => fibMoveEnd(c, it.node, fibEnd(to)));
}
function fibDraw() { // 圆点、起点高亮、提示
  const svg = $('#mSvgEl'), box = $('#mFib'); if (!svg || !box) return; const F = MAP.fib; svg.classList.toggle('fib-edit', !!F);
  $$('[data-n]', svg).forEach(n => { n.classList.toggle('fib-from', !!F && n.dataset.n === F.from); n.classList.remove('fib-to'); });
  const p = F && MAP.G.pairs.find(p => p.id === MAP.sel), a = p && MAP.at.get(p.a), b = p && MAP.at.get(p.b), mid = r => [r.x + r.w / 2, r.y + r.h / 2];
  const dot = (id, r, o) => { const [x, y] = borderPoint(r, ...mid(o)); return `<circle class="wend" data-end="${esc(id)}" cx="${x}" cy="${y}" r="8"/>`; };
  box.innerHTML = '<path class="wire-new" d=""/>' + (a && b && mapCards().has(p.a) && mapCards().has(p.b) ? dot(p.a, a, b) + dot(p.b, b, a) : '');
  const h = $('#mHint'); if (!h) return; h.classList.toggle('edit', !!F); if (!F) return;
  const from = F.from && MAP.G.nodes.get(F.from), btn = (k, t) => `<button class="btn sm" type="button" data-f="${k}">${esc(t)}</button>`;
  h.innerHTML = `<span data-raw="1">${esc(from ? L3(`从 ${nmEn(from.label)} 接到：点另一头的区域或地点`, `From ${nmEn(from.label)}: click the area or place at the other end`, `Od ${nmEn(from.label)}: kliknite zonu ili mesto na drugom kraju`)
    : p ? L3('拖线头的圆点到别的区域 = 改接；加芯、拆除在右边', 'Drag a dot to another area to move that end; add cores or remove on the right', 'Prevucite tačku na drugu zonu za premeštanje; dodavanje i uklanjanje je desno')
      : L3('从一个区域拖到另一个区域 = 接光缆；也可以依次点两个区域。点线可以改接、拆除', 'Drag from one area to another to connect a cable, or click two areas in turn. Click a line to move or remove it', 'Prevucite od zone do zone za novi kabl ili kliknite dve zone redom. Kliknite liniju za premeštanje ili uklanjanje'))}</span>`
    + (from ? btn('out', L3('外部地点…', 'Outside place…', 'Spoljno mesto…')) + btn('cancel', T('取消')) : '');
  $$('[data-f]', h).forEach(b => b.onclick = () => { const id = F.from; F.from = null; fibDraw(); if (b.dataset.f === 'out') fibDialog({ ends: [fibEnd(id), { place: '' }] }); });
}

/* ---------- 一条总图线里有哪几根光缆 ---------- */
const fibCores = ls => ls.reduce((n, l) => n + Math.max(1, portAtoms(l['A端端口']).length, portAtoms(l['B端端口']).length), 0);
function fibCables(p) {
  const by = new Map();
  for (const l of p.links) {
    const k = [lc(l['A端设备']), lc(l['B端设备'])].sort().join('\u0001'), node = s => 'A:' + fibArea(dev(l[s + '端设备'])), s = node('A') === p.a ? 'A' : 'B';
    if (!by.has(k)) by.set(k, { links: [], devs: { [p.a]: dev(l[s + '端设备'])['设备名'], [p.b]: dev(l[otherSide(s) + '端设备'])['设备名'] } }); by.get(k).links.push(l);
  }
  const cs = [...by.values()], cores = c => fibCores(c.links);
  for (const c of cs) { c.pair = p; c.text = `${fibShort(c.devs[p.a])} ↔ ${fibShort(c.devs[p.b])}`; c.info = L3(`${cores(c)} 芯`, `${cores(c)} cores`, `vlakana: ${cores(c)}`); }
  return [...cs, ...[...p.odf, ...p.cables].map(R => ({ pair: p, route: R.r, R, text: `${nmEn(R.r['起点'])} → ${nmEn(R.r['终点'])}`, info: [nmEn(R.r['光缆 / 芯数']), L3('只有去向', 'route only', 'samo trasa')].filter(Boolean).join(' · ') }))];
}
// 同一根缆在「光缆去向」里的记录：两头认得出是同两台设备
// 只认写明设备名的，推断出来的不连带改
const devAtText = t => { t = str(t).trim(); return t ? dev(t) || dev(t.split(/\s+/)[0]) : null; };
const fibRoutesOf = c => rows('routes').filter(r => { const ds = ['起点', '终点'].map(k => lc((devAtText(r[k]) || {})['设备名'])); return Object.values(c.devs).every(n => ds.includes(lc(n))); });
function fibPick(p, fn) {
  const cs = fibCables(p); if (cs.length === 1) { fn(cs[0]); return; }
  const body = document.createElement('div'); body.className = 'fib-pick'; body.dataset.raw = '1';
  body.innerHTML = cs.map((c, i) => `<button class="btn" type="button" data-i="${i}"><b>${esc(c.text)}</b><span>${esc(c.info)}</span></button>`).join('');
  openModal({ title: L3('这条线上有几根光缆，要改哪一根？', 'Several cables run here. Which one?', 'Ovde ima više kablova. Koji menjate?'), body, buttons: [{ label: '取消' }] });
  $$('[data-i]', body).forEach(b => b.onclick = () => { modalClose(); fn(cs[+b.dataset.i]); });
}
function fibDrawer(p) {
  const cs = fibCables(p), nm = id => nmEn(MAP.G.nodes.get(id).label), b = (k, i, t, cls = '') => `<button class="btn sm ${cls}" type="button" data-k="${k}" data-i="${i}">${esc(t)}</button>`;
  const move = id => L3(`改「${nm(id)}」这头`, `Move ${nm(id)} end`, `Premesti kraj: ${nm(id)}`);
  openDrawer(`<h2><span data-raw="1">${esc(nm(p.a))} ↔ ${esc(nm(p.b))}</span></h2>`, `<div><button class="btn sm primary" type="button" id="fbAdd" data-raw="1">${esc(L3('＋ 这两处之间再接一根', '+ Another cable between these', '+ Još jedan kabl ovde'))}</button></div>` + cs.map((c, i) => `<div class="fib-cable"><h3 class="dr-h" data-raw="1">${esc(c.text)} <span class="mono">${esc(c.info)}</span></h3>
    <div class="btngroup" data-raw="1">${b('a', i, move(p.a))}${b('b', i, move(p.b))}${b('add', i, c.route ? L3('接上端口', 'Connect ports', 'Poveži portove') : L3('加芯', 'Add cores', 'Dodaj vlakna'))}${b('del', i, L3('拆除…', 'Remove…', 'Ukloni…'), 'danger')}</div>${c.route ? routesTableHTML([c.route]) : linksTableHTML(c.links)}</div>`).join(''), body => {
    bindRowLinks(body); $('#fbAdd', body).onclick = () => fibDialog({ ends: [fibEnd(p.a), fibEnd(p.b)] });
    $$('[data-k]', body).forEach(x => x.onclick = () => {
      const c = cs[+x.dataset.i], k = x.dataset.k;
      if (k === 'del') fibRemove(c); else if (k === 'add') fibDialog({ ends: [p.a, p.b].map(id => ({ ...fibEnd(id), dev: fibDevAt(c, id) })), cores: c.route ? parseInt(str(c.route['光缆 / 芯数']).match(/\d+/)?.[0], 10) || 0 : 0 });
      else fibMoveEnd(c, k === 'a' ? p.a : p.b, null);
    });
  });
  S.drawerCur = { t: 'map', id: p.id };
}
// 这根缆在这一头的设备名（去向记录可能只知道区域）
function fibDevAt(c, id) {
  if (!c.route) return c.devs[id];
  const d = [c.R.sd, c.R.ed].find(d => d && 'A:' + fibArea(d) === id); return d ? d['设备名'] : '';
}
function fibMoveEnd(c, id, to) {
  const p = c.pair, other = p.other(id);
  fibDialog({ cable: c, moving: id, ends: [{ ...fibEnd(other), dev: fibDevAt(c, other) }, to || { ...fibEnd(id), dev: fibDevAt(c, id) }], cores: c.route ? parseInt(str(c.route['光缆 / 芯数']).match(/\d+/)?.[0], 10) || 0 : 0 });
}

/* ---------- 拆除 ---------- */
function fibRemove(c) {
  const rs = c.route ? [] : fibRoutesOf(c), body = document.createElement('div'); body.className = 'fib-del'; body.dataset.raw = '1';
  const row = (attr, t) => `<label><input type="checkbox" ${attr} checked> <span>${t}</span></label>`;
  body.innerHTML = `<p>${esc(L3('勾上的会从台账里删掉，可以「撤销」。', 'Ticked records are deleted from the register; Undo brings them back.', 'Označeni zapisi se brišu iz evidencije; „Poništi” ih vraća.'))}</p><div class="fib-rows">${c.route ? row(`data-r="${c.route._id}"`, esc(c.text)) : c.links.map(l => row(`data-l="${l._id}"`, `<b class="mono">${esc(l['线缆编号'])}</b> ${esc(nmEn(l['A端端口']))} → ${esc(nmEn(l['B端端口']))}`)).join('')}
    ${rs.map(r => row(`data-r="${r._id}"`, `${esc(T('光缆去向'))}: ${esc(nmEn(r['起点']))} → ${esc(nmEn(r['终点']))} ${esc(nmEn(r['光缆 / 芯数']))}`)).join('')}</div>`;
  openModal({ title: L3('拆除 ', 'Remove ', 'Ukloni ') + c.text, body, buttons: [{ label: '取消' }, { label: '删除', danger: true, onClick: () => {
    const ops = [['links', 'l'], ['routes', 'r']].flatMap(([sheet, k]) => { const ids = new Set($$(`[data-${k}]:checked`, body).map(x => x.dataset[k])); return rows(sheet).map((row, index) => ({ t: 'del', sheet, row, index })).filter(o => ids.has(o.row._id)).reverse(); });
    if (!ops.length) return false; commit(ops, '删除行');
  } }] });
}

/* ---------- 接光缆 / 改接 ---------- */
// ends[1] 是可以改的那一头（新接时两头都能改）；moving 时 ends[0] 固定
function fibDialog({ ends, cable = null, moving = null, cores = 0 }) {
  const E = ends.map(e => ({ area: e.area || '', dev: e.dev || '', place: e.place || '' })), links = cable && !cable.route ? cable.links : null, route0 = cable && cable.route;
  const moved = new Set((links || []).map(l => l._id)), rs = links ? fibRoutesOf(cable) : [], sideAt = links && links.map(l => lc(l['A端设备']) === lc(E[0].dev) ? 'A' : 'B'); // 固定那头是 A 还是 B
  let R = [], n = cores, typeOwn = false; const body = document.createElement('div'); body.className = 'fib'; body.dataset.raw = '1';
  const places = [...MAP.G.nodes.values()].filter(x => !x.area).map(x => x.label);
  const col = i => { const lock = moving && i === 0; return `<fieldset><legend>${esc(lock ? L3('这头不动', 'This end stays', 'Ovaj kraj ostaje') : moving ? L3('改接到', 'Move to', 'Premesti na') : i ? L3('另一头', 'Other end', 'Drugi kraj') : L3('这一头', 'One end', 'Jedan kraj'))}</legend>
    <select data-a="${i}" aria-label="${esc(T('区域'))}"${lock ? ' disabled' : ''}>${namedOptions(S.idx.areas, E[i].area, nmEn)}<option value="${FIB_OUT}"${E[i].area ? '' : ' selected'}>${esc(L3('外部地点…', 'Outside place…', 'Spoljno mesto…'))}</option></select>
    <select data-d="${i}" aria-label="${esc(T('设备'))}"${lock ? ' disabled' : ''}></select><input data-p="${i}" list="fibPlaces" value="${esc(E[i].place)}" placeholder="${esc(L3('地点名称', 'Name of the place', 'Naziv mesta'))}"${lock ? ' disabled' : ''}>
    <label class="st">${esc(L3('从哪个口开始', 'First port', 'Prvi port'))}<select data-s="${i}"${lock ? ' disabled' : ''}></select></label></fieldset>`; };
  body.innerHTML = `<div class="fib-ends">${col(0)}${col(1)}</div><datalist id="fibPlaces">${places.map(x => `<option value="${esc(x)}">`).join('')}</datalist>
    <div class="fib-opts"><label>${esc(L3('芯数', 'Cores', 'Vlakana'))}<input type="number" id="fbN" min="1" max="288" inputmode="numeric"></label>
      <label>${esc(T('状态'))}<select id="fbSt"></select></label><label id="fbTyL">${esc(T('线缆类型'))}<select id="fbTy"><option value=""></option>${namedOptions((S.state.options['线缆类型'] || []).map(str), '', v => str(disp('links', '线缆类型', v)))}</select></label></div>
    <label class="chk"><input type="checkbox" id="fbNo"> ${esc(L3('端口还不知道，只记光缆去向', 'Ports not known yet: record the route only', 'Portovi još nisu poznati: upiši samo trasu'))}</label>
    ${rs.length ? `<label class="chk"><input type="checkbox" id="fbRs" checked> ${esc(L3(`「光缆去向」里的 ${rs.length} 条记录一起改`, `Also change ${rs.length} record(s) in fibre routes`, `Izmeni i zapise u trasama optike: ${rs.length}`))}</label>` : ''}
    <div class="fib-rows" id="fbRows"></div><div class="fib-sum" id="fbSum" aria-live="polite"></div>`;
  const q = s => $(s, body), D = i => E[i].area && dev(E[i].dev), noPorts = () => route0 || !D(0) || !D(1) || (!links && q('#fbNo').checked);
  // 可以选的端口；原来是两芯一条的，在配线架上仍按两芯选
  const opts = (d, pair) => { const ps = devPorts(d).filter(p => portMedia(d, p) !== 'copper'); return pair && str(d['类型']) === 'ODF' ? [...new Set(ps.map(p => { const m = p.match(PORT_RE); if (!m || !(+m[1] % 2)) return ''; const b = String(+m[1] + 1).padStart(m[1].length, '0'); return ps.includes(`${b}口${m[2]}`) ? `${m[1]}/${b}口${m[2]}` : ''; }).filter(Boolean))] : ps; };
  const on = (d, a) => linksAtPort(d['设备名'], a).filter(x => !moved.has(x.link._id));
  const taken = (d, p) => portAtoms(p).some(a => on(d, a).length >= portLimit(d)), hasCable = (d, p) => portAtoms(p).some(a => on(d, a).some(x => cableGroup(x.link['线缆类型']) !== 'patch'));
  const good = (d, p) => p && !taken(d, p) && !hasCable(d, p);
  const issue = (r, i) => {
    const out = [];
    for (const k of [0, 1]) {
      if (links && k === 0) continue; const d = D(k), p = r.p[k], at = nmEn(p);
      if (!p) out.push([1, L3('没有选端口', 'No port chosen', 'Port nije izabran')]);
      else if (p === '未记录') continue;
      else if (taken(d, p)) out.push([1, L3(`${at} 已接满`, `${at} is full`, `${at} je zauzet`)]);
      else if (R.some((x, j) => j < i && x.on && portAtoms(x.p[k]).some(a => portAtoms(p).includes(a)))) out.push([1, L3(`${at} 上面已经选过`, `${at} is chosen twice`, `${at} je izabran dvaput`)]);
      else if (hasCable(d, p)) out.push([0, L3(`${at} 已经有一条光缆`, `${at} already has a cable`, `${at} već ima kabl`)]);
      else { const f = portAtoms(p).map(a => portFlags(d['备注'])[a]).find(Boolean); if (f) out.push([0, `${at}: ${f}`]); }
    }
    return out;
  };
  const fill = start => { // 按顺序排；接满的、已有光缆的不跳号，只是不勾
    if (noPorts()) { R = []; return; }
    if (links) {
      const d = D(1), same = !start && links.every((l, i) => { const p = str(l[otherSide(sideAt[i]) + '端端口']); return p === '未记录' || (opts(d, isPaired(p)).includes(p) && !taken(d, p)); });
      const at = {}; R = links.map((l, i) => { const was = str(l[otherSide(sideAt[i]) + '端端口']), pair = isPaired(was), ps = opts(d, pair), key = pair ? 1 : 0; if (at[key] === undefined) { const s = q('[data-s="1"]').value; at[key] = Math.max(0, ps.findIndex(p => portAtoms(p).includes(s))); }
        return { l, pair, on: true, p: [str(l[sideAt[i] + '端端口']), same || was === '未记录' ? was : ps[at[key]++] || ''] }; });
    } else {
      const ps = [0, 1].map(i => opts(D(i))), s = [0, 1].map(i => Math.max(0, ps[i].indexOf(q(`[data-s="${i}"]`).value)));
      R = Array.from({ length: Math.max(0, Math.min(n, Math.max(ps[0].length - s[0], ps[1].length - s[1]))) }, (_, k) => ({ on: false, p: [ps[0][s[0] + k] || '', ps[1][s[1] + k] || ''] })); R.forEach(r => { r.on = good(D(0), r.p[0]) && good(D(1), r.p[1]); });
    }
  };
  const starts = () => [0, 1].forEach(i => { // 默认从第一个还没有光缆的口开始
    const d = D(i), ps = d ? opts(d) : [], first = links && i === 1 && lc(E[1].dev) === lc(cable.devs[moving]) ? ps[0] : ps.find(p => good(d, p)) || ps[0]; q(`[data-s="${i}"]`).innerHTML = namedOptions(ps, first, nmEn);
  });
  const numbers = () => { let id = ''; return R.map(r => { if (r.l) return str(r.l['线缆编号']); if (!r.on) return ''; if (!id) id = suggestLinkId(E[0].dev, E[1].dev, q('#fbTy').value); else { const m = id.match(/^(.*?)(\d+)$/); id = m ? m[1] + String(+m[2] + 1).padStart(m[2].length, '0') : ''; } return id; }); };
  const problem = () => {
    const name = i => E[i].area || E[i].place.trim();
    if (!name(0) || !name(1)) return L3('请写外部地点的名称', 'Enter the name of the outside place', 'Upišite naziv spoljnog mesta');
    if (!E[0].area && !E[1].area) return L3('至少有一头要在台账的区域里', 'At least one end must be an area in the register', 'Bar jedan kraj mora biti zona iz evidencije');
    if (E[0].area && E[0].area === E[1].area) return L3('两头在同一个区域：请到「区域图 → 编辑连线」里接', 'Both ends are in one area: use Area diagram → Edit connections', 'Oba kraja su u istoj zoni: koristite Šema zone → Izmena veza');
    if (links && noPorts()) return L3('请选要改接到哪台配线架', 'Choose the patch panel to move to', 'Izaberite razdelnik na koji se premešta');
    if (noPorts()) return '';
    if (!R.some(r => r.on)) return L3('没有勾选要接的芯', 'No cores ticked', 'Nijedno vlakno nije označeno');
    if (R.some((r, i) => r.on && issue(r, i).some(x => x[0]))) return L3('有端口不能接，请改端口或去掉勾', 'Some ports cannot be used: change them or untick', 'Neki portovi ne mogu da se koriste: promenite ih ili skinite oznaku');
    return q('#fbTy').value ? '' : L3('请选择线缆类型', 'Choose the cable type', 'Izaberite tip kabla');
  };
  const table = () => {
    const only = noPorts(), ids = numbers(), box = q('#fbRows'), top = box.scrollTop;
    q('#fbTyL').style.visibility = only ? 'hidden' : ''; q('#fbNo').disabled = !!cable || !D(0) || !D(1); $$('.st', body).forEach((x, i) => { x.style.visibility = only || (links && !i) ? 'hidden' : ''; }); q('#fbN').disabled = !!links;
    const st = only ? '去向状态' : '状态', ol = (S.state.options[st] || []).map(str), sel = q('#fbSt'); if (sel.dataset.k !== st) { sel.dataset.k = st; sel.innerHTML = namedOptions(ol, ol.includes('待核实') ? '待核实' : ol[0], v => str(disp(only ? 'routes' : 'links', '状态', v))); }
    const pick = (r, i, k) => links && k === 0 ? `<span class="mono">${esc(nmEn(r.p[0]))}</span>` : `<select data-row="${i}" data-e="${k}" aria-label="${esc(T('端口'))}">${namedOptions([...new Set([r.p[k], ...opts(D(k), r.pair), ...(links ? ['未记录'] : [])])], r.p[k], nmEn)}</select>`;
    box.innerHTML = only ? `<p class="mut">${esc(links ? '' : L3('配线架或端口还不知道，这次只记光缆从哪到哪；以后点这条线，再点「接上端口」。', 'The panel or ports are not known, so only the route is recorded. Later click the line and choose “Connect ports”.', 'Razdelnik ili portovi nisu poznati, pa se upisuje samo trasa. Kasnije kliknite liniju i izaberite „Poveži portove”.'))}</p>`
      : `<table class="dict-t"><thead><tr><th></th><th>${esc(fibShort(E[0].dev))}</th><th>${esc(fibShort(E[1].dev))}</th><th>${esc(T('线缆编号'))}</th><th></th></tr></thead><tbody>${R.map((r, i) => { const is = issue(r, i); return `<tr><td><input type="checkbox" data-on="${i}" aria-label="${i + 1}"${r.on ? ' checked' : ''}${links ? ' disabled' : ''}></td><td>${pick(r, i, 0)}</td><td>${pick(r, i, 1)}</td><td class="mono">${esc(ids[i])}</td><td class="${is.some(x => x[0]) ? 'bad' : 'mut'}">${esc(is.map(x => x[1]).join('；'))}</td></tr>`; }).join('')}</tbody></table>`;
    box.scrollTop = top; const pr = problem(), c = R.filter(r => r.on).length;
    q('#fbSum').textContent = pr || (only ? L3('只记光缆去向', 'Route only', 'Samo trasa') : links ? L3(`改接 ${c} 条连线`, `${c} connections will be moved`, `Premešta se veza: ${c}`) : L3(`接 ${c} 芯，每芯一条连线`, `${c} cores, one connection each`, `Vlakana: ${c}, po jedna veza`)); q('#fbSum').classList.toggle('bad', !!pr);
  };
  const autoType = () => { if (typeOwn || noPorts()) return; const r = R.find(r => r.on) || R[0]; if (!r) return; const sel = q('#fbTy'), t = autoCable({ dev: E[0].dev, port: r.p[0] }, { dev: E[1].dev, port: r.p[1] }, links ? links[0]['线缆类型'] : '').type; if (t && ![...sel.options].some(o => o.value === t)) sel.add(new Option(str(disp('links', '线缆类型', t)), t)); sel.value = t; };
  const redo = start => { fill(start); autoType(); table(); };
  const devs = i => {
    const e = E[i], list = e.area ? rows('devices').filter(d => str(d['区域']) === e.area && str(d['设备名']) && (FIB_TYPES.includes(str(d['类型'])) || lc(d['设备名']) === lc(e.dev))).sort((a, b) => (str(a['类型']) !== 'ODF') - (str(b['类型']) !== 'ODF') || coll.compare(a['柜号'], b['柜号']) || coll.compare(shortName(a), shortName(b))) : [];
    const odf = list.filter(d => str(d['类型']) === 'ODF'); if (!cable && !e.dev && odf.length === 1) e.dev = str(odf[0]['设备名']); // 只有一台就直接选好
    q(`[data-d="${i}"]`).innerHTML = `<option value="">${esc(L3('哪台配线架还不知道', 'Patch panel not known', 'Razdelnik nije poznat'))}</option>` + list.map(d => `<option value="${esc(d['设备名'])}"${lc(d['设备名']) === lc(e.dev) ? ' selected' : ''}>${esc(fibShort(d['设备名']) + (str(d['类型']) === 'ODF' ? '' : ' · ' + T(d['类型'])))}</option>`).join('');
    q(`[data-d="${i}"]`).style.display = e.area ? '' : 'none'; q(`[data-p="${i}"]`).style.display = e.area ? 'none' : '';
  };
  const count = () => { if (!cores && !links) { const c = [0, 1].map(i => D(i) ? opts(D(i)).filter(p => good(D(i), p)).length : 0).filter(Boolean); n = Math.min(12, ...c); } q('#fbN').value = links ? fibCores(links) : n || ''; };
  body.addEventListener('change', e => {
    const t = e.target, k = t.dataset;
    if (k.a !== undefined) { E[k.a].area = t.value === FIB_OUT ? '' : t.value; E[k.a].dev = ''; devs(k.a); starts(); count(); redo(); }
    else if (k.d !== undefined) { E[k.d].dev = t.value; starts(); count(); redo(); }
    else if (k.s !== undefined) redo(true);
    else if (k.on !== undefined) { R[k.on].on = t.checked; table(); }
    else if (k.row !== undefined) { const r = R[k.row]; r.p[k.e] = t.value; if (!links) r.on = !issue(r, +k.row).some(x => x[0]); table(); }
    else if (t.id === 'fbNo') redo(); else if (t.id === 'fbTy') { typeOwn = true; table(); }
  });
  body.addEventListener('input', e => { const t = e.target; if (t.dataset.p !== undefined) { E[t.dataset.p].place = t.value; table(); } else if (t.id === 'fbN') { cores = n = Math.min(288, Math.max(0, parseInt(t.value, 10) || 0)); redo(); } });
  [0, 1].forEach(devs); starts(); count(); redo();
  const routeLevel = (odf, st) => { const want = !odf ? '区域级' : st === '已记录' ? '配线架级（已核实）' : '配线架级（推断）', lv = (S.state.options['光缆层级'] || []).map(str); return lv.find(x => x.startsWith(want)) || lv[0] || want; };
  const routeVal = () => { // 有配线架的那头放起点（追去向时按起点的设备认区域）
    const [a, b] = !D(0) && D(1) ? [E[1], E[0]] : [E[0], E[1]], st = q('#fbSt').value, text = e => e.dev || e.area || e.place.trim();
    return { '层级': routeLevel(!!dev(a.dev), st), '起点': text(a), '终点': text(b), '终点对应本表区域': b.area, '光缆 / 芯数': n ? n + '芯' : '', '状态': st };
  };
  openModal({
    title: cable ? L3('改接光缆', 'Move a cable', 'Premeštanje kabla') : L3('接光缆', 'Connect a cable', 'Povezivanje kabla'), body, wide: true,
    buttons: [{ label: '取消' }, { label: cable ? L3('确认改接', 'Move', 'Premesti') : L3('接上', 'Connect', 'Poveži'), primary: true, onClick: () => {
      const pr = problem(); if (pr) { toast(pr, true); return false; }
      const ops = [], st = q('#fbSt').value, type = q('#fbTy').value; let label = '新增连接表', show = 'port';
      if (route0) {
        // 固定那头的文字原样保留；只有一头知道设备时设备写在起点（追去向按起点的设备认区域）
        const first = endId(routeEnds(route0).s) === cable.pair.other(moving), keep = { text: str(route0[first ? '起点' : '终点']), area: E[0].area }, to = { text: E[1].dev || E[1].area || E[1].place.trim(), area: E[1].area };
        const isDev = x => !!devAtText(x.text), swap = first ? !isDev(keep) && isDev(to) : !isDev(to) && isDev(keep), [a, b] = first !== swap ? [keep, to] : [to, keep], v = routeVal();
        const o = { '起点': a.text, '终点': b.text, '状态': v['状态'] }, lv = str(route0['层级']), had = str(route0['光缆 / 芯数']);
        if (b !== keep || swap) o['终点对应本表区域'] = b.area;
        if (n && !new RegExp(`(^|\\D)${n}(\\D|$)`).test(had)) o['光缆 / 芯数'] = n + '芯';
        if (isDev(a) !== lv.startsWith('配线架')) o['层级'] = routeLevel(isDev(a), v['状态']);
        for (const [c, x] of Object.entries(o)) ops.push(...setCellOps('routes', route0, c, x)); label = '编辑光缆去向'; show = '';
      } else if (noPorts()) { const r = Object.assign(blankRow('routes'), routeVal()); ops.push({ t: 'ins', sheet: 'routes', row: r, index: rows('routes').length }); label = '新增光缆去向'; show = str(r['层级']).startsWith('配线架') ? 'odf' : 'area'; }
      else if (links) {
        links.forEach((l, i) => { const s = otherSide(sideAt[i]), v = { [s + '端设备']: E[1].dev, [s + '端端口']: R[i].p[1], '线缆类型': typeOwn ? type : autoCable({ dev: E[0].dev, port: R[i].p[0] }, { dev: E[1].dev, port: R[i].p[1] }, l['线缆类型'], l._id).type || type }; const o = Object.entries(v).flatMap(([c, x]) => setCellOps('links', l, c, x)); if (o.length) ops.push(...o, ...setCellOps('links', l, '状态', st)); });
        const old = lc(cable.devs[moving]);
        if (rs.length && q('#fbRs').checked && lc(E[1].dev) !== old) for (const r of rs) { const first = lc(devAtText(r['起点'])['设备名']) === old; ops.push(...setCellOps('routes', r, first ? '起点' : '终点', E[1].dev), ...(first ? [] : setCellOps('routes', r, '终点对应本表区域', E[1].area)), ...setCellOps('routes', r, '状态', '待核实')); }
        label = '编辑连接表';
      } else {
        const ids = numbers(); let at = rows('links').length; R.forEach((r, i) => { if (r.on) ops.push({ t: 'ins', sheet: 'links', index: at++, row: Object.assign(blankRow('links'), { '线缆编号': ids[i], 'A端设备': E[0].dev, 'A端端口': r.p[0], 'B端设备': E[1].dev, 'B端端口': r.p[1], '线缆类型': type, '状态': st }) }); });
      }
      if (!ops.length) { toast(L3('没有变化', 'Nothing changed', 'Nema promene')); return; }
      if (show && !MAP.opts[show]) { MAP.opts[show] = true; const c = $(`#v-map [data-k="${show}"]`); if (c) c.checked = true; }
      closeDrawer(); commit(ops, label); toast(L3('已改好，点「保存」后别人才看得到', 'Done. Others see it after you press Save', 'Gotovo. Drugi vide posle klika na Sačuvaj'));
      const id = e => endId(e.area ? { area: e.area } : { place: e.place.trim() }), p = MAP.G.pairs.find(p => [p.a, p.b].includes(id(E[0])) && [p.a, p.b].includes(id(E[1]))); if (p && CUR === 'map') mapSelect(p.id);
    } }],
  });
}
