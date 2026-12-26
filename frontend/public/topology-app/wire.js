'use strict';
/* ===== 在机柜面板上拖动改连线（用户 2026-12-26） + 线缆类型自动分类 =====
   电脑：从端口拖到端口 = 新增；点一条线，拖它一头的圆点（或拖已接满的端口）= 改接。
   手机、跨区域：点第一个端口，再点第二个端口；中间可以平移、切换区域，或「从列表选」。
   都要在弹窗里确认，一次改动 = 一次 commit（可撤销），保存仍走「保存」按钮。 */
const WIRE = { on: false, act: null, sel: null, drag: null }; // act: {from:{dev,port}} 新增 | {link, side} 改接这一头；sel: 选中的连线 _id

/* ---------- 线缆类型自动分类 ---------- */
function cableGroup(t) {
  t = str(t);
  if (/网线|Cat\s*\d/i.test(t)) return 'copper';
  if (!t.includes('光')) return '';
  return /室外/.test(t) ? 'outdoor' : /光缆/.test(t) ? 'trunk' : /跳线/.test(t) ? 'patch' : 'fiber';
}
const CABLE_DEFAULT = { patch: '光跳线（接头未记录）', trunk: '光缆（柜间）', outdoor: '室外光缆', fiber: '光纤（类型未记录）', copper: '网线（类别未记录）' };
// a / b = {dev, port}；keep = 改接前的类型（同一类就保留，不丢掉 LC-LC、Cat6 这些细节）；skip = 正在改的连线
function autoCable(a, b, keep = '', skip = '') {
  const da = dev(a.dev), db = dev(b.dev); if (!da || !db) return { type: '', why: '' };
  const ma = portMedia(da, firstAtom(a.port) || ''), mb = portMedia(db, firstAtom(b.port) || '');
  if (ma && mb && ma !== mb) return { type: '', conflict: true, why: L3('一头是光口，一头是电口，请核对端口，再手动选类型', 'One end is fibre and the other copper: check the ports, then choose the type', 'Jedan kraj je optički, a drugi bakarni: proverite portove, pa izaberite tip') };
  const areaA = str(da['区域']), areaB = str(db['区域']), cabA = str(da['柜号']), cabB = str(db['柜号']);
  const group = (ma || mb) !== 'fiber' ? 'copper' : !areaA || !areaB ? 'fiber' : areaA !== areaB ? 'outdoor' : !cabA || !cabB ? 'fiber' : cabA !== cabB ? 'trunk' : 'patch';
  const fits = t => { const g = cableGroup(t); return g === group || (group === 'fiber' && !!g && g !== 'copper'); };
  if (keep && fits(keep)) return { type: keep, why: L3('和原来同一类，保留', 'Same kind as before, kept', 'Ista vrsta kao ranije, zadržano') };
  const why = {
    patch: L3('光口，同一个柜 → 光跳线', 'Fibre ports, same cabinet → patch cord', 'Optički portovi, isti ormar → spojni kabl'),
    trunk: L3('光口，同一区域、不同柜 → 柜间光缆', 'Fibre ports, same area, different cabinets → cable between cabinets', 'Optički portovi, ista zona, različiti ormari → kabl između ormara'),
    outdoor: L3('光口，不同区域 → 室外光缆', 'Fibre ports, different areas → outdoor cable', 'Optički portovi, različite zone → spoljni kabl'),
    fiber: L3('光口，柜号或区域没登记 → 光纤', 'Fibre ports, cabinet or area not recorded → fibre', 'Optički portovi, ormar ili zona nisu upisani → optika'),
    copper: ma || mb ? L3('电口 → 网线', 'Copper ports → network cable', 'Bakarni portovi → mrežni kabl') : L3('端口没写光 / 电，按网线算，请核对', 'Ports not marked fibre or copper; taken as network cable, please check', 'Nije upisano da li su portovi optički; uzet je mrežni kabl, proverite'),
  }[group];
  // 这两台之间已有的同类线都是同一种 → 用那一种
  const pairKey = (x, y) => [lc(x), lc(y)].sort().join('\u0001'), both = pairKey(da['设备名'], db['设备名']), same = new Set(linksOf(da['设备名']).filter(l => l._id !== skip && pairKey(l['A端设备'], l['B端设备']) === both).map(l => str(l['线缆类型'])).filter(fits));
  if (same.size === 1) return { type: [...same][0], why: why + L3('；和这两台之间已有的线一样', '; same as the existing cable between these two', '; isto kao postojeći kabl između ova dva uređaja') };
  const opts = (S.state.options['线缆类型'] || []).map(str);
  const type = opts.includes(CABLE_DEFAULT[group]) ? CABLE_DEFAULT[group] : opts.find(o => cableGroup(o) === group) || opts.find(fits) || '';
  return { type, why };
}

/* ---------- 端口能不能接 ---------- */
const portLimit = d => str(d['类型']) === 'ODF' ? 2 : 1;
const portRoom = (d, atom, skip) => linksAtPort(d['设备名'], atom).filter(x => x.link._id !== skip).length < portLimit(d);
const endName = e => `${nmEn(e.dev)} ${nmEn(e.port)}`;
const sideEnd = (l, s) => ({ dev: str(l[s + '端设备']), port: str(l[s + '端端口']) });
const otherSide = s => s === 'A' ? 'B' : 'A';
const isPaired = p => /^\d+\/\d+口/.test(str(p));
// 配线架上和这个口成对的写法（01/02口）；旁边那个口不存在或接满了 = ''
function pairPort(d, atom, skip) {
  if (str(d['类型']) !== 'ODF') return '';
  const had = linksAtPort(d['设备名'], atom).map(x => str(x.link[x.side + '端端口'])).find(isPaired);
  let text = had;
  if (!text) { const m = atom.match(PORT_RE); if (!m) return ''; const n = +m[1], lo = n % 2 ? n : n - 1, z = v => String(v).padStart(m[1].length, '0'); if (lo < 1) return ''; text = `${z(lo)}/${z(lo + 1)}口${m[2]}`; }
  const ports = devPorts(d);
  return portAtoms(text).every(a => ports.includes(a) && portRoom(d, a, skip)) ? text : '';
}
// 正在接的线放到这个端口行不行；行 = ''，不行 = 原因
function dropIssue(act, name, atom) {
  const d = dev(name), l = act.link && linkById(act.link); if (!d || (act.link && !l)) return L3('设备不在清单里', 'The device is not in the list', 'Uređaj nije u spisku');
  const fixed = act.link ? sideEnd(l, otherSide(act.side)) : act.from, same = e => lc(e.dev) === lc(name) && portAtoms(e.port).some(a => lc(a) === lc(atom));
  const has = (x, p) => p === '未记录' || devPorts(x).includes(p); // 选好以后端口可能被撤销掉
  if (!has(d, atom) || (!l && dev(fixed.dev) && !has(dev(fixed.dev), fixed.port))) return L3('端口已经不在了，请重新选', 'The port no longer exists; start again', 'Port više ne postoji; počnite ponovo');
  if (same(fixed)) return L3('两头不能是同一个端口', 'Both ends cannot be the same port', 'Oba kraja ne mogu biti isti port');
  if (l && same(sideEnd(l, act.side))) return L3('就是原来的端口，没有变化', 'This is the current port; nothing changes', 'To je trenutni port; nema promene');
  if (!l && !(dev(fixed.dev) && (fixed.port === '未记录' || portRoom(dev(fixed.dev), fixed.port)))) return L3('起点的端口已经接满了，请重新选', 'The first port is now full; start again', 'Prvi port je sada zauzet; počnite ponovo');
  if (atom !== '未记录' && !portRoom(d, atom, act.link)) return L3('这个端口已经接满，请先改接或删除原来的线', 'This port is full: move or delete the existing connection first', 'Port je zauzet: prvo premestite ili obrišite postojeću vezu');
  return '';
}
// 光口 / 电口对得上（对不上也能接，但不提示成可以放，确认时会提醒）
function mediaFits(act, name, atom) {
  const l = act.link && linkById(act.link), f = l ? sideEnd(l, otherSide(act.side)) : act.from, fd = dev(f.dev); if (!fd) return true;
  const a = portMedia(fd, firstAtom(f.port) || ''), b = portMedia(dev(name), atom); return !a || !b || a === b;
}

/* ---------- 状态和画面 ---------- */
function wireToggle(on) {
  const keep = AREA.mode === 'panel' && { zoom: AREA.zoom, tx: AREA.tx, ty: AREA.ty };
  WIRE.on = on; WIRE.act = WIRE.sel = null; closeDrawer(); AREA.focus = null;
  if (on) AREA.mode = 'panel';
  buildAreaView();
  if (keep) { Object.assign(AREA, keep); vpApply(AREA); }
}
function wireSet(act, sel = null) { WIRE.act = act; WIRE.sel = sel; if (AREA.focus) applyFocus(null); wireDecorate(); }
function wireEsc() { if (WIRE.drag) { WIRE.drag.dead = true; WIRE.drag = null; wireSet(null); return true; } if (!WIRE.on || (!WIRE.act && !WIRE.sel)) return false; wireSet(null); return true; }
function wireDecorate() {
  const svg = $('#aSvgEl'); if (!svg || CUR !== 'area') return;
  const on = WIRE.on && AREA.mode === 'panel', act = on && WIRE.act, L = AREA.layout;
  svg.classList.toggle('wire-edit', on); svg.classList.toggle('wiring', !!act);
  if (!on) return;
  if (WIRE.sel && !linkById(WIRE.sel)) WIRE.sel = null;
  if (act && act.link && !linkById(act.link)) WIRE.act = null;
  const cur = WIRE.act;
  $$('rect.pbox', svg).forEach(p => p.classList.toggle('can', !!cur && !dropIssue(cur, p.dataset.dev, p.dataset.port) && mediaFits(cur, p.dataset.dev, p.dataset.port)));
  const id = WIRE.sel || (cur && cur.link); $$('[data-link]', svg).forEach(x => x.classList.toggle('hl', x.dataset.link === id));
  const l = id && linkById(id), dot = (e, cls, side) => { if (!L.devs.has(lc(e.dev))) return ''; const a = anchor(L, e.dev, e.port, null); return `<circle class="wend ${cls}"${side ? ` data-side="${side}"` : ''} cx="${a.x}" cy="${a.y}" r="7"/>`; };
  if (!$('#aEdit')) { wireHint(); return; } // 这个区域没有设备
  $('#aEdit').innerHTML = '<path class="wire-new" d=""/>' + (l ? ['A', 'B'].map(s => dot(sideEnd(l, s), cur && cur.side === s ? 'moving' : cur ? 'fixed' : '', s)).join('') : cur && cur.from ? dot(cur.from, 'fixed') : '');
  wireHint();
}
function wireHint() {
  const h = $('#aHint'); if (!h) return; h.classList.toggle('edit', WIRE.on && AREA.mode === 'panel');
  if (!WIRE.on || AREA.mode !== 'panel') return;
  const act = WIRE.act, l = linkById(act ? act.link : WIRE.sel), btn = (k, t, c = '') => `<button class="btn sm ${c}" type="button" data-w="${k}">${esc(t)}</button>`;
  const id = l && (l['线缆编号'] || T('无编号')); let text, btns = '';
  if (act) {
    text = l ? L3(`${id}：点这一头要改到的端口`, `${id}: click the new port for this end`, `${id}: kliknite novi port za ovaj kraj`) + ` (${endName(sideEnd(l, act.side))})`
      : L3(`从 ${endName(act.from)} 接到：点另一个端口，可以先切换区域`, `From ${endName(act.from)}: click the other port; you can switch areas first`, `Od ${endName(act.from)}: kliknite drugi port; možete prvo promeniti zonu`);
    btns = btn('list', L3('从列表选…', 'Choose from list…', 'Izaberi sa liste…')) + btn('cancel', T('取消'));
  } else if (l) {
    text = `${id}: ${endName(sideEnd(l, 'A'))} → ${endName(sideEnd(l, 'B'))}`;
    btns = btn('A', L3('改 A 端', 'Move end A', 'Premesti kraj A')) + btn('B', L3('改 B 端', 'Move end B', 'Premesti kraj B')) + btn('del', T('删除'), 'danger') + btn('cancel', T('取消'));
  } else text = L3('从端口拖到端口 = 新增；点一条线再拖圆点 = 改接；也可以依次点两个端口', 'Drag port to port to add; click a line and drag its dot to move an end; or click two ports in turn', 'Prevucite od porta do porta za novu vezu; kliknite liniju i prevucite tačku za premeštanje; ili kliknite dva porta redom');
  h.innerHTML = `<span data-raw="1">${esc(text)}</span>${btns}`;
  $$('[data-w]', h).forEach(b => b.onclick = () => {
    const k = b.dataset.w;
    if (k === 'cancel') wireSet(null); else if (k === 'list') wirePicker(WIRE.act); else if (k === 'del') deleteRow('links', l); else wireSet({ link: l._id, side: k });
  });
}

// 指针下面是什么：线画在端口上面，端口和圆点优先
function wireHit(e) {
  const all = document.elementsFromPoint(e.clientX, e.clientY); if (!all[0] || !all[0].closest('#aSvgEl')) return null;
  return all.find(x => x.matches('.wend')) || all.find(x => x.matches('rect.pbox')) || all[0];
}

/* ---------- 点 ---------- */
function wireClick(t, e) {
  t = wireHit(e) || t;
  const h = t.closest('.wend'); if (h && h.dataset.side && !WIRE.act) { wireSet({ link: WIRE.sel, side: h.dataset.side }); return; }
  const p = t.closest('rect.pbox'); if (p) { wirePort(p.dataset.dev, p.dataset.port, e); return; }
  if (WIRE.act) { const n = t.closest('.node'), x = n && AREA.layout.devs.get(n.dataset.n); if (x) wirePicker(WIRE.act, x.d); return; }
  const w = t.closest('[data-link]'); wireSet(null, w ? w.dataset.link : null);
}
function wirePort(name, atom, e) {
  if (WIRE.act) { wireConnect(WIRE.act, name, atom); return; }
  const d = dev(name), ls = linksAtPort(name, atom), from = { dev: d['设备名'], port: atom };
  if (!ls.length) { wireSet({ from }); return; }
  const far = x => `${x.link['线缆编号'] || T('无编号')} → ${endName(x.other)}`;
  popMenu(e.clientX, e.clientY, [
    portRoom(d, atom) && { label: L3('从这个端口再接一条线', 'Add another connection from this port', 'Dodaj još jednu vezu sa ovog porta'), fn: () => wireSet({ from }) },
    ...ls.map(x => ({ label: L3('把这一头改接到别处：', 'Move this end: ', 'Premesti ovaj kraj: ') + far(x), fn: () => wireSet({ link: x.link._id, side: x.side }) })),
    ...ls.map(x => ({ label: L3('把对面那头改接到别处：', 'Move the far end: ', 'Premesti drugi kraj: ') + far(x), fn: () => wireSet({ link: x.link._id, side: otherSide(x.side) }) })),
    ...ls.map(x => ({ label: L3('删除：', 'Delete: ', 'Obriši: ') + far(x), danger: true, fn: () => deleteRow('links', x.link) })),
  ]);
}

/* ---------- 拖（鼠标、触控笔；手指拖 = 平移） ---------- */
const wirePoint = e => { const r = $(AREA.wrap).getBoundingClientRect(); return { x: (e.clientX - r.left - AREA.tx) / AREA.zoom, y: (e.clientY - r.top - AREA.ty) / AREA.zoom }; };
AREA.grab = (t, e) => {
  if (!WIRE.on || WIRE.act || AREA.mode !== 'panel' || e.pointerType === 'touch' || e.button) return null;
  t = wireHit(e) || t; const h = t.closest('.wend'), p = t.closest('rect.pbox'), L = AREA.layout; let act = null;
  if (h && h.dataset.side) act = { link: WIRE.sel, side: h.dataset.side };
  else if (p) {
    const d = dev(p.dataset.dev), ls = linksAtPort(p.dataset.dev, p.dataset.port);
    act = portRoom(d, p.dataset.port) ? { from: { dev: d['设备名'], port: p.dataset.port } } : ls.length === 1 ? { link: ls[0].link._id, side: ls[0].side } : { full: true };
  }
  if (!act) return null;
  let at = wirePoint(e); const grab = at;
  if (act.link) { const f = sideEnd(linkById(act.link), otherSide(act.side)); if (L.devs.has(lc(f.dev))) at = anchor(L, f.dev, f.port, null); }
  return { act, grab, at };
};
AREA.moveItem = (it, dx, dy, e) => {
  if (it.act.full || it.dead) return;
  if (WIRE.act !== it.act) { WIRE.drag = it; wireSet(it.act); }
  const x = it.grab.x + dx, y = it.grab.y + dy, svg = $('#aSvgEl'), t = wireHit(e), p = t && t.closest('rect.pbox');
  const path = $('.wire-new', svg); if (path) path.setAttribute('d', `M${it.at.x},${it.at.y} L${x},${y}`);
  $$('.pbox.drop', svg).forEach(b => b !== p && b.classList.remove('drop')); if (p && p.classList.contains('can')) p.classList.add('drop');
};
AREA.dropItem = (it, e) => {
  WIRE.drag = null; if (it.dead) return;
  if (it.act.full) { toast(L3('这个端口接了两条线，请先点要改的那一条', 'This port has two connections: click the one to move first', 'Port ima dve veze: prvo kliknite onu koju premeštate'), true); return; }
  const t = e && wireHit(e), p = t && t.closest('rect.pbox'), n = t && t.closest('.node');
  wireSet(null, it.act.link || null);
  if (p) { if (!(it.act.from && p.dataset.dev === it.act.from.dev && p.dataset.port === it.act.from.port)) wireConnect(it.act, p.dataset.dev, p.dataset.port); }
  else if (n) { const x = AREA.layout.devs.get(n.dataset.n); if (x) wirePicker(it.act, x.d); }
};

/* ---------- 从列表选（别的区域、没有画端口的设备） ---------- */
function wirePicker(act, d0) {
  const l = act.link && linkById(act.link), cur = d0 || dev(l ? l[act.side + '端设备'] : act.from.dev);
  const body = document.createElement('div'); body.className = 'form';
  body.innerHTML = `<label for="wpArea">${esc(T('区域'))}</label><select id="wpArea" data-raw="1">${namedOptions(S.idx.areas, cur ? str(cur['区域']) : '', nmEn)}</select>
    <label for="wpDev">${esc(T('设备'))}</label><select id="wpDev" data-raw="1"></select><label for="wpPort">${esc(T('端口'))}</label><select id="wpPort" data-raw="1"></select><div class="help" id="wpHelp"></div>`;
  const A = $('#wpArea', body), D = $('#wpDev', body), P = $('#wpPort', body);
  const ports = () => {
    const d = dev(D.value), ok = d ? devPorts(d).filter(p => !dropIssue(act, D.value, p)) : [], fit = ok.filter(p => mediaFits(act, D.value, p));
    P.innerHTML = d ? namedOptions([...fit, ...ok.filter(p => !fit.includes(p)), '未记录'], '', p => nmEn(p) + (p !== '未记录' && linksAtPort(D.value, p).length ? L3('（已有一条）', ' (one connection)', ' (jedna veza)') : '')) : '';
    $('#wpHelp', body).textContent = L3('只列还能接的端口', 'Only ports with room are listed', 'Prikazani su samo slobodni portovi');
  };
  const devs = sel => {
    const list = rows('devices').filter(d => str(d['区域']) === A.value && str(d['设备名'])).sort((a, b) => coll.compare(a['柜号'], b['柜号']) || coll.compare(shortName(a), shortName(b)));
    D.innerHTML = list.map(d => `<option value="${esc(d['设备名'])}"${sel === d ? ' selected' : ''}>${esc([nmEn(d['柜号']), nmEn(shortName(d)), T(d['类型'])].filter(Boolean).join(' · '))}</option>`).join(''); ports();
  };
  A.onchange = () => devs(); D.onchange = ports; devs(cur);
  openModal({ title: L3('接到哪个端口', 'Connect to which port', 'Na koji port'), body, buttons: [{ label: '取消' }, { label: L3('下一步', 'Next', 'Dalje'), primary: true, onClick: () => { if (D.value && P.value) wireConnect(act, D.value, P.value); return false; } }] });
}

/* ---------- 确认并写入 ---------- */
function wireConnect(act, name, atom) {
  const d = dev(name), known = atom !== '未记录', issue = dropIssue(act, name, atom); if (issue) { toast(issue, true); return; }
  const l = act.link && linkById(act.link), fixed = l ? sideEnd(l, otherSide(act.side)) : act.from, old = l && sideEnd(l, act.side), to = { dev: d['设备名'], port: atom };
  const fd = dev(fixed.dev); let pTo = known ? pairPort(d, atom, act.link) : '', pFrom = !l && fd ? pairPort(fd, fixed.port) : '';
  if (fd === d && portAtoms(pTo).some(a => portAtoms(pFrom || fixed.port).includes(a))) pTo = pFrom = ''; // 同一台配线架的 01 接 02：不能成对
  const hasPair = (n, a) => linksAtPort(n, a).some(x => x.link !== l && isPaired(x.link[x.side + '端端口']));
  const paired = l ? isPaired(old.port) : hasPair(fixed.dev, fixed.port) || (known && hasPair(name, atom));
  const auto = autoCable(fixed, to, l ? l['线缆类型'] : '', act.link || '');
  const stOpts = (S.state.options['状态'] || []).map(str), st0 = stOpts.includes('待核实') ? '待核实' : l ? str(l['状态']) : stOpts[0] || '';
  const ends = pair => { const t = { ...to, port: pair && pTo ? pTo : atom }, f = { ...fixed, port: pair && pFrom ? pFrom : fixed.port }; return l && act.side === 'A' ? [t, f] : [f, t]; };
  const line = es => es.map(endName).map(esc).join(' → ');
  // 按实际要接的每一芯提醒：备注里的端口问题、同一口第二条跳线
  const warnings = pair => {
    const es = ends(pair), out = auto.conflict ? [auto.why] : [];
    if (l && paired && !pTo && str(d['类型']) === 'ODF' && known) out.push(L3(`原来是两芯（${old.port}），旁边的端口没有空，只能接一芯`, `It was a pair (${nmEn(old.port)}); the next port is taken, so only one core can be connected`, `Bio je par (${nmEn(old.port)}); susedni port je zauzet, pa se povezuje samo jedno vlakno`));
    for (const x of l ? [es[act.side === 'A' ? 0 : 1]] : es) for (const a of portAtoms(x.port)) {
      const n = endName({ dev: x.dev, port: a }), xd = dev(x.dev), flag = xd && portFlags(xd['备注'])[a]; if (flag) out.push(`${n}: ${T('备注')} “${flag}”`);
      if (cableGroup(auto.type) === 'patch' && linksAtPort(x.dev, a).some(y => y.link !== l && cableGroup(y.link['线缆类型']) === 'patch')) out.push(L3(`${n} 已经有一条跳线，请核对是不是接错了口`, `${n} already has a patch cord: check the port`, `${n} već ima spojni kabl: proverite port`));
    }
    return out.map(w => `<div class="help err">${esc(w)}</div>`).join('');
  };
  const body = document.createElement('div'), canPair = !!(pTo || pFrom), id0 = l ? '' : suggestLinkId(fixed.dev, to.dev, auto.type);
  body.innerHTML = `<div class="form wire-form" data-raw="1">
    ${l ? `<label>${esc(L3('改之前', 'Before', 'Pre'))}</label><div class="was">${line([sideEnd(l, 'A'), sideEnd(l, 'B')])}</div>` : ''}
    <label>${esc(l ? L3('改之后', 'After', 'Posle') : L3('新连线', 'New connection', 'Nova veza'))}</label><div id="wcLine"></div>
    ${canPair ? `<label></label><label class="chk"><input type="checkbox" id="wcPair"${paired ? ' checked' : ''}> ${esc(L3('两芯一起接', 'Connect both cores of the pair', 'Poveži oba vlakna u paru'))} (${esc([pFrom, pTo].filter(Boolean).map(nmEn).join(' → '))})</label>` : ''}
    ${l ? '' : `<label for="wcId">${esc(T('线缆编号'))}</label><input id="wcId" class="mono" value="${esc(id0)}">`}
    <label for="wcType">${esc(T('线缆类型'))}</label><select id="wcType"><option value=""></option>${namedOptions([...new Set([auto.type, ...(S.state.options['线缆类型'] || []).map(str)])].filter(Boolean), auto.type, v => str(disp('links', '线缆类型', v)))}</select>
    <div class="help">${esc(auto.conflict ? '' : L3('自动分类：', 'Set automatically: ', 'Automatski: ') + auto.why)}</div>
    <label for="wcSt">${esc(T('状态'))}</label><select id="wcSt">${namedOptions(stOpts, st0, v => str(disp('links', '状态', v)))}</select>
    <div class="warns" id="wcWarn"></div></div>`;
  const pair = () => canPair && $('#wcPair', body).checked, show = () => { $('#wcLine', body).innerHTML = line(ends(pair())); $('#wcWarn', body).innerHTML = warnings(pair()); };
  if (canPair) $('#wcPair', body).onchange = show; show();
  if (!l) { // 编号里有线缆类别：换类型就重新取号，自己写过的不动
    const no = $('#wcId', body), ty = $('#wcType', body); let own = false; no.oninput = () => { own = true; };
    ty.onchange = () => { if (!own) no.value = suggestLinkId(fixed.dev, to.dev, ty.value); };
  }
  openModal({
    title: l ? L3('改接 ', 'Move ', 'Premesti ') + (l['线缆编号'] || T('无编号')) : L3('新增连线', 'Add connection', 'Dodaj vezu'), body,
    buttons: [{ label: '取消' }, { label: l ? L3('确认改接', 'Move', 'Premesti') : '添加', primary: true, onClick: () => {
      const [a, b] = ends(pair()), type = $('#wcType', body).value, val = { 'A端设备': a.dev, 'A端端口': a.port, 'B端设备': b.dev, 'B端端口': b.port, '线缆类型': type, '状态': $('#wcSt', body).value };
      if (!type) { toast(L3('请选择线缆类型', 'Choose the cable type', 'Izaberite tip kabla'), true); return false; }
      const late = dropIssue(act, name, atom); if (late) { toast(late, true); return false; } // 弹窗开着时按了撤销、重做
      if (l) { WIRE.act = null; WIRE.sel = l._id; commit(Object.entries(val).flatMap(([c, v]) => setCellOps('links', l, c, v)), '编辑连接表'); }
      else {
        const id = $('#wcId', body).value.trim();
        if (id && S.idx.idCount.get(lc(id))) { toast(L3('线缆编号已经有了：', 'Cable number already used: ', 'Broj kabla već postoji: ') + id, true); return false; }
        WIRE.act = null;
        const r = Object.assign(blankRow('links'), val, { '线缆编号': id }); WIRE.sel = r._id;
        commit([{ t: 'ins', sheet: 'links', row: r, index: rows('links').length }], '新增连接表');
      }
      toast(L3('已改好，点「保存」后别人才看得到', 'Done. Others see it after you press Save', 'Gotovo. Drugi vide posle klika na Sačuvaj'));
    } }],
  });
}
