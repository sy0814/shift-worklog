'use strict';
/* ===== 列表、曲线、报警记录、报表、设置 ===== */
(() => {
  const A = APP, { h, t } = A;
  const srcName = c => A.meta.sources.find(s => s.code === c)?.name || t('source', { x: c });
  const select = (opts, val, fn, more = {}) => h('select', { ...more, onchange: e => fn(e.target.value) }, opts.map(([k, l]) => h('option', { value: k, selected: k === val }, l)));

  // ---- 列表 ----
  const L = { q: '', src: '', bad: false, off: false, sel: new Set(), selOff: new Set() }; // off = 看停用的点，勾选另记一份
  const picked = () => L.off ? L.selOff : L.sel;
  A.pages.list = async (v, spot, here) => {
    const flow = A.offline || A.disp.tabs().includes('flow'); // 不给看流程图的就没有「用在哪」
    const again = !A.offline && A.plc.ready; if (!A.offline && !again) { await A.plc.load().catch(() => {}); if (!here()) return; } // 取不到不挡着看数据
    let limit = spot?.limit || 200, rows = new Map(); let cols = A.disp.columns();
    const count = h('span', { class: 'muted' }), body = h('tbody'), more = h('button', { onclick: () => { limit += 200; build(); } }, t('loadMore')), trend = h('button', { class: 'primary', onclick: () => { if (picked().size > 8) A.toast(t('max8')); else A.go('trend', [...picked()]); } }), offBtn = h('button', { onclick: () => setActive().catch(A.fail) });
    const all = h('input', { type: 'checkbox', 'aria-label': t('pickAll'), title: t('pickAll'), onchange: e => { for (const id of rows.keys()) picked()[e.target.checked ? 'add' : 'delete'](id); build(); } });
    const q = h('input', { type: 'search', placeholder: t('search'), 'aria-label': t('search'), value: L.q, oninput: e => { L.q = e.target.value; limit = 200; build(); } });
    const heads = () => [!A.offline && all, ...cols.map(k => t(A.disp.COLS[k])), !A.offline && t('chkCol'), A.meta.can_edit && '', flow && ''].filter(x => x !== false).map(x => h('th', { class: x === t('value') ? 'num' : '' }, x)), top = h('tr', {}, heads());
    const checked = h('span', { class: 'muted' });
    v.append(h('div', { class: 'row gap' }, q, select([['', t('all')], ...A.meta.sources.map(s => [s.code, srcName(s.code)])], L.src, x => { L.src = x; build(); }, { 'aria-label': t('sources') }), h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: L.bad, onchange: e => { L.bad = e.target.checked; build(); } }), t('onlyBad')), !A.offline && h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: L.todo, onchange: e => { L.todo = e.target.checked; limit = 200; build(); } }), t('chkOnly')), !A.offline && h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: L.off, onchange: e => { L.off = e.target.checked; limit = 200; build(); } }), t('showOff')), count, !A.offline && checked, h('span', { class: 'grow' }), !A.offline && h('button', { onclick: () => A.calc.open() }, t('clTitle')), !A.offline && A.meta.can_export && h('button', { onclick: () => A.vars.save(match()).catch(A.fail) }, t('vExport')), A.meta.can_edit && !A.offline && [A.meta.can_import && h('button', { onclick: () => A.vars.open(() => { if (body.isConnected) build(); }) }, t('vImport')), A.meta.can_import && h('button', { onclick: () => A.plc.open(() => { if (body.isConnected) A.go('list'); }).catch(A.fail) }, t('plcTImport')), offBtn], !A.offline && trend),
      h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, top), body)), h('div', { class: 'row', style: 'margin-top:10px' }, more));
    const wide = v.querySelector('.scroll');
    const problem = n => !n.fresh || n.over || n.out;
    const match = () => { const k = L.q.trim().toLowerCase(); return pool().filter(p => (!L.src || p.source === L.src) && (!k || [p.item_id, p.alias, p.name_zh, p.name_sr, p.name_en, ...(A.offline ? [] : A.plc.of(p.id))].some(s => s && s.toLowerCase().includes(k))) && (L.off || !L.bad || problem(A.now(p.id))) && (!L.todo || A.offline || !p.name_checked)); };
    const pool = () => A.points.filter(p => L.off ? !p.active && !p.source_deleted : A.usable(p));
    const shownSel = () => [...rows.keys()].filter(id => picked().has(id)); // 停用、恢复只管表格里看得见的
    const showSel = () => {
      const s = picked(), ids = [...rows.keys()]; trend.textContent = t('showSel', { x: s.size }); trend.disabled = !s.size; offBtn.disabled = !shownSel().length; offBtn.textContent = t(L.off ? 'turnOn' : 'turnOff');
      all.checked = ids.length > 0 && ids.every(id => s.has(id)); all.indeterminate = !all.checked && ids.some(id => s.has(id));
    };
    /** 停用 / 恢复勾选的点：停用后不显示、不记录、不报警，历史还在 */
    async function setActive() {
      const on = L.off, s = picked(), ids = shownSel(); if (!ids.length) return;
      if (!on && !await A.ask(t('turnOffAsk', { x: ids.length }), t('turnOff'), true)) return;
      await A.call('/points', { method: 'PUT', slow: true, body: ids.map(id => ({ id, active: on })) }); ids.forEach(id => s.delete(id)); await A.loadPoints(); if (body.isConnected) build(); A.toast(t('saved'));
    }
    function build() {
      const now = A.disp.columns(); if (now.join() !== cols.join()) { cols = now; top.replaceChildren(...heads()); } // 刚有了（或者清空了）连接、组、地址
      const m = match(); rows = new Map(); count.textContent = t('shown', { a: Math.min(limit, m.length), b: pool().length }); checked.textContent = t('chkCount', { a: pool().filter(p => p.name_checked).length, b: pool().length }); more.hidden = m.length <= limit;
      body.replaceChildren(...m.slice(0, limit).map(p => {
        const c = { val: h('td', { class: 'num' }), q: h('td'), at: h('td', { class: 'nw' }) };
        c.tr = h('tr', { 'data-k': p.id }, !A.offline && h('td', {}, h('input', { type: 'checkbox', 'aria-label': A.pname(p), checked: picked().has(p.id), onchange: e => { picked()[e.target.checked ? 'add' : 'delete'](p.id); showSel(); } })), cols.map(k => ({ name: () => h('td', {}, A.name(p)), tag: () => h('td', { class: 'tagcode' }, p.item_id), value: () => c.val, unit: () => h('td', {}, p.unit), limits: () => h('td', { class: 'nw' }, p.lo == null && p.hi == null ? '' : `${p.lo == null ? '' : A.fmt(p.lo, p, false)} ～ ${p.hi == null ? '' : A.fmt(p.hi, p, false)}`), quality: () => c.q, time: () => c.at, source: () => h('td', { class: 'nw' }, srcName(p.source)), ...Object.fromEntries(A.offline ? [] : A.plc.KEYS.map((x, i) => [x, () => h('td', { class: 'nw plcCell' }, A.plc.of(p.id)[i])])) })[k]()), !A.offline && h('td', { class: 'nw' }, checkCell(p, build)), A.meta.can_edit && h('td', {}, h('button', { onclick: () => editPoint(p, build) }, t('editR'))), flow && h('td', {}, h('button', { class: 'nw wuBtn', title: t('wuTip'), onclick: async e => { const b = e.currentTarget; b.disabled = true; try { await A.manage.where(p, here, () => ({ id: p.id, limit, top: v.scrollTop, left: wide.scrollLeft, y: rows.get(p.id)?.tr.getBoundingClientRect().top ?? 0 })); } catch (x) { if (here()) A.fail(x); } finally { b.disabled = false; } } }, t('wuBtn'))));
        rows.set(p.id, c); return c.tr;
      })); fill(); showSel();
    }
    /** 从「用在哪」回来：滚到原来的地方，那一行还在屏幕上原来的高度，闪一下；那一行没了（停用、恢复正常）就停在原来的位置 */
    function comeBack(s) {
      v.scrollTop = s.top; wide.scrollLeft = s.left; const tr = rows.get(s.id)?.tr; if (!tr) return;
      v.scrollTop += tr.getBoundingClientRect().top - s.y; tr.querySelector('.wuBtn')?.focus({ preventScroll: true }); tr.dataset.back = ''; setTimeout(() => { delete tr.dataset.back; }, 3000);
    }
    /** 一个点一个点地核对：看着备注和现场对上了才点；点错了再点一下取消。故意不做批量。 */
    function checkCell(p, redraw) {
      const text = () => t(p.name_checked ? 'chkDone' : 'chkDo');
      if (!A.meta.can_edit) return h('span', { class: 'pill ' + (p.name_checked ? 'good' : '') }, p.name_checked ? t('chkDone') : '—');
      return h('button', { type: 'button', class: 'chkBtn' + (p.name_checked ? ' primary' : ''), 'aria-pressed': String(p.name_checked), disabled: !p.name_zh, title: p.name_zh ? '' : t('chkEmpty'), onclick: async () => {
        try { const [saved] = await A.call('/points', { method: 'PUT', body: [{ id: p.id, name_checked: !p.name_checked, seen: p.name_zh }] }); Object.assign(p, saved); redraw(); }
        catch (e) { A.fail(e); await A.loadPoints(); redraw(); }
      } }, text());
    }
    function fill() { for (const [id, c] of rows) { const n = A.now(id), k = n.q == null ? 'none' : !n.fresh && n.good ? 'none' : n.good ? 'good' : (n.q & 192) === 64 ? 'unc' : 'bad', lim = n.over || n.out, key = [n.v, n.q, n.at, k, n.over, n.out].join(); if (c.key === key) continue; c.key = key; c.val.textContent = n.fresh || n.v == null ? A.fmt(n.v, n.p) : `(${A.fmt(n.v, n.p)})`; c.tr.className = n.fresh ? '' : 'bad'; c.val.classList.toggle('over', !!n.over); c.val.classList.toggle('out', !n.over && !!n.out); /* 质量那一列可以不显示，报警要在数值上也看得出 */ c.q.replaceChildren(h('span', { class: 'pill ' + (n.over ? 'bad' : lim ? 'warn' : { good: 'good', bad: 'bad', unc: 'warn', none: '' }[k]) }, lim ? t('e_' + lim) : k === 'none' && n.q != null ? t('st_stale') : t('q_' + k))); c.at.textContent = A.time(n.at); } }
    A.kb.rove(body, 'input,button'); build(); if (spot) comeBack(spot);
    // 别人可能刚导入过：列可能变多，刚回来的那一行还要亮着
    const since = Date.now(), rest = v.scrollTop, side = wide.scrollLeft; if (again) A.plc.load().then(x => { if (!x || !here()) return; const still = spot && Date.now() - since < 3000 && v.scrollTop === rest && wide.scrollLeft === side && (A.kb.idle() || rows.get(spot.id)?.tr.contains(document.activeElement)); build(); if (still) comeBack(spot); /* 人已经在滚、在搜了就不拉回去 */ }).catch(() => {});
    A.onPoints = build; A.onLive = () => { if (L.bad && !L.off) { const now = match().slice(0, limit).map(p => p.id).join(); if (now !== [...rows.keys()].join()) { build(); return; } } fill(); };
  };
  function editPoint(p, done) {
    const plc = A.plc.of(p.id), was = Object.fromEntries(A.plc.KEYS.map((k, i) => [k, plc[i]])), o = { ...p, ...was }, id = k => 'pt_' + k, lab = k => h('label', { htmlFor: id(k) }, t({ name_zh: 'cZh', name_sr: 'cSr', name_en: 'cEn' }[k] || k)), inp = (k, more = {}) => [lab(k), h('input', { id: id(k), value: o[k] ?? '', maxLength: 120, ...more, oninput: e => { o[k] = e.target.value.trim(); } })], nmb = (k, more = {}) => [lab(k), A.number(o[k], x => { o[k] = x; }, { id: id(k), ...more })];
    /** 界限 + 持续多少秒才报警 */
    const lim = k => { const [l, box] = nmb(k); return [l, h('div', { class: 'limitRow' }, box, h('span', {}, t('lasting')), A.number(o[k + '_delay'] ?? 5, x => { o[k + '_delay'] = x; }, { class: 'sec', min: 0, max: 3600, int: true, required: true, 'aria-label': `${t(k)} · ${t('lasting')} ${t('secThen')}` }), h('span', {}, t('secThen')))]; };
    const err = h('div', { class: 'err' }), NM = ['name_zh', 'name_sr', 'name_en'], again = h('input', { type: 'checkbox', checked: NM.some(k => p[k]) }), sure = h('input', { type: 'checkbox', checked: p.name_checked, onchange: e => { o.name_checked = e.target.checked; } }); /* 打开时没有备注就不清空别的语言，可能刚有人填了 */
    const box = h('div', {}, h('p', { class: 'muted tagcode', style: 'margin-bottom:10px' }, p.item_id), h('div', { class: 'form' }, h('span'), h('p', { class: 'muted' }, t('cHint')), inp('name_zh', { oninput: e => { o.name_zh = e.target.value.trim(); sure.checked = o.name_checked = !!o.name_zh; } }), inp('name_sr'), inp('name_en'), NM.some(k => p[k]) && [h('span'), h('label', { class: 'check' }, again, t('cAgain'))], [h('span'), h('label', { class: 'check' }, sure, t('chkBox'))], inp('unit', { maxLength: 30 }), A.plc.ready && A.plc.KEYS.flatMap(k => inp(k, { maxLength: 1024 })), p.kind !== 'bool' && [...nmb('decimals', { min: 0, max: 6, int: true, required: true }), ...lim('lo'), ...lim('hi'), h('span'), h('p', { class: 'muted' }, t('delayHint')), h('span'), h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: o.alarm, onchange: e => { o.alarm = e.target.checked; } }), t('alarmOn'))]), err);
    A.dialog(t('editPoint'), box, [[t('cancel'), '', null], [t('save'), 'primary kb-ctrl', async () => {
        err.textContent = ''; if (!A.valid(box)) return false;
        const ch = { id: p.id }; for (const k of ['name_zh', 'name_sr', 'name_en', 'unit', 'decimals', 'lo', 'hi', 'lo_delay', 'hi_delay', 'alarm']) if ((o[k] ?? null) !== (p[k] ?? null)) ch[k] = o[k] ?? null;
        const moved = A.plc.KEYS.filter(k => o[k] !== was[k]); if (moved.length) { for (const k of moved) ch[k] = o[k]; ch.base_plc = plc; }
        if (!!o.name_checked !== !!p.name_checked || (o.name_checked && ['name_zh', 'name_sr', 'name_en'].some(k => k in ch))) ch.name_checked = !!o.name_checked; // 改了名又勾着 = 改的人核对过了
        if (ch.name_checked) ch.seen = p.name_zh || ''; // 打开之后别人改过备注就不能算核对
        const mine = NM.filter(k => k in ch), redo = again.checked && mine.length === 1 && ch[mine[0]];
        if (redo) { await A.loadPoints(); if (NM.some(k => A.byId.get(p.id)?.[k] !== p[k])) { err.textContent = t('cChanged'); done(); return false; } } // 要清空另外两种，先看有没有人刚改过
        if (redo) for (const k of NM) if (k !== mine[0]) ch[k] = ''; // 空着的由服务器翻译
        const lims = 'lo' in ch || 'hi' in ch || 'alarm' in ch; // 以前存的界限不合规矩，也不挡着改名称
        if (lims && o.lo != null && o.hi != null && o.lo >= o.hi) { err.textContent = t('x_lohi'); return false; }
        if (lims && p.kind !== 'bool' && o.alarm && o.lo == null && o.hi == null) { err.textContent = t('x_nolimit'); return false; }
        if (Object.keys(ch).length > 1) { await A.call('/points', { method: 'PUT', slow: true, body: [ch] }).catch(async e => { if (e.status === 409) { await Promise.all([A.loadPoints(), A.plc.load()]); done(); } /* 重新打开就是最新的 */ throw e; }); await A.loadPoints(); if (moved.length) await A.plc.load(); done(); A.toast(t('saved')); }
      }]]);
  }

  // ---- 曲线 ----
  const T = { ids: [], span: null, start: null, end: null, follow: true, group: null };
  // 曲线组和上次看的点跟账号走，换电脑也一样
  let groups = [], shared = [], sharedTurn = 0, lastSaved = '', lastTimer = 0;
  const lastBody = () => ({ point_ids: T.ids, span: (T.span ?? 3600e3) / 1000 });
  let lastBusy = false;
  /** 一次只发一个，发完再看有没有更新的；失败 10 秒后再试 */
  async function saveLast() {
    clearTimeout(lastTimer); lastTimer = 0; if (lastBusy) return; lastBusy = true;
    try { for (let s; (s = JSON.stringify(lastBody())) !== lastSaved;) { await A.call('/trend-groups/last', { method: 'PUT', keepalive: true, body: JSON.parse(s) }); lastSaved = s; } }
    catch (e) { if (e.status !== 403 && e.status !== 401) lastTimer = setTimeout(saveLast, 10000); } finally { lastBusy = false; }
  }
  const saveSoon = () => { clearTimeout(lastTimer); lastTimer = setTimeout(saveLast, 1000); };
  addEventListener('pagehide', () => { if (lastTimer) saveLast(); });
  /** 自己的组 key = p:编号，推送的 key = l:编号；两边的编号会重复 */
  const allGroups = () => [...groups.map(g => ({ key: 'p:' + g.id, name: g.name, point_ids: g.point_ids, span: g.span, own: g })), ...shared.map(x => ({ key: x.ref, name: A.lib.say(x.names), point_ids: x.data.point_ids, span: x.data.span, item: x }))];
  const loadShared = async () => { const mine = ++sharedTurn, r = await A.lib.list('trend'); if (mine === sharedTurn) shared = r.items; };
  /** 打开页面时读一次；读不到不挡着看数据 */
  A.loadGroups = async () => {
    try { const r = await A.call('/trend-groups'); groups = r.groups; if (r.last) { T.ids = r.last.point_ids.filter(i => A.byId.has(i)); T.span = r.last.span * 1000; L.sel = new Set(T.ids.filter(i => i > 0 && A.usable(A.byId.get(i)))); } lastSaved = JSON.stringify(lastBody()); } catch { /* 下次打开再读 */ }
  };
  A.pages.trend = async (v, ids, here) => {
    T.span ??= A.disp.get('span') * 1000;
    if (ids) { T.ids = ids.slice(0, 8); T.group = null; } T.ids = T.ids.filter(i => A.byId.has(i));
    const real = () => T.ids.filter(i => i > 0); // 计算测点不能导出、不能推送
    const chips = h('div', { class: 'chips' }), info = h('span', { class: 'muted' });
    const local = ms => { const d = new Date(ms - new Date(ms).getTimezoneOffset() * 60000); return d.toISOString().slice(0, 16); };
    const from = h('input', { type: 'datetime-local', 'aria-label': t('from') }), to = h('input', { type: 'datetime-local', 'aria-label': t('to') });
    const plot = A.plot({ ids: T.ids, span: T.span, onRange: P => {
      T.follow = P.follow; if (P.follow && A.SPANS.some(x => x[1] === P.span) && T.span !== P.span) { T.span = P.span; saveSoon(); } // 只记常用的几档，缩放出来的不记
      const [a, b] = P.range(); if (!P.follow) { T.start = a; T.end = b; } if (document.activeElement !== from && document.activeElement !== to) { from.value = local(a); to.value = local(b); } mark(P); drawGroups();
    }, onLoad: P => { csvBtn.disabled = !P.got || !real().length; info.textContent = P.got ? A.stepText(P.got.step) : ''; } });
    const [btns, mark] = A.plotBar(() => plot, span => { T.span = span; saveSoon(); plot.show({ span }); });
    const many = { all: true, calc: true, max: 8, have: () => T.ids, add: ids => setIds([...T.ids, ...ids].slice(0, 8)) }, several = A.manyButton(many);
    const add = A.picker(null, id => { if (id == null || T.ids.includes(id)) return; if (T.ids.length >= 8) { A.toast(t('max8')); return; } setIds([...T.ids, id]); }, { many, clear: true, all: true, calc: true, placeholder: t('addPoint'), label: t('addPoint') }); // 已删来源的历史也能查
    const setIds = x => { T.ids = x; L.sel = new Set(x.filter(i => i > 0 && A.usable(A.byId.get(i)))); saveSoon(); csvBtn.disabled = true; heads(); plot.setIds(x); };
    // ---- 曲线组 ----
    let boxKey = ''; const box = h('div', { class: 'row gap' }), group = () => allGroups().find(g => g.key === T.group), newMark = g => g.item && A.lib.fresh(g.item) ? ` · ${t('lbNew')}` : '';
    function drawGroups() {
      if (!group()) T.group = null; const g = group(), same = g && g.span * 1000 === T.span && g.point_ids.join() === T.ids.join();
      const key = JSON.stringify([groups, shared, T.group, T.ids, T.span]); if (key === boxKey) return; boxKey = key; // 自动刷新时不重画，免得正在点的下拉框被关掉
      box.replaceChildren(h('b', {}, t('groups')), groupPick(x => {
        const n = allGroups().find(y => y.key === x); T.group = n?.key ?? null; if (!n) { drawGroups(); return; } if (n.item) A.lib.look(n.item);
        T.span = n.span * 1000; plot.span = T.span; plot.follow = true; setIds(n.point_ids.filter(i => A.byId.has(i)));
      }),
      h('button', { disabled: !T.ids.length, onclick: () => groupForm() }, t('groupNew')), h('button', { disabled: !g || same || !T.ids.length || !!g.item && !g.item.can_edit, onclick: () => (g.item ? putShared(g.item) : putGroup(g.own, g.name)).then(() => A.toast(t('saved'))).catch(A.fail) }, t('groupUpdate')),
      h('button', { disabled: !g || !!g.item && !g.item.can_edit, onclick: () => g.item ? share(g) : groupForm(g.own) }, t('rename')), ...[h('button', { class: 'danger', disabled: !g || !!g.item && !g.item.can_delete, onclick: () => (g.item ? delShared(g.item) : delGroup(g.own)).catch(A.fail) }, t('del')),
      A.meta.can_edit && h('button', { disabled: g?.item?.can_edit ? false : !T.ids.length, onclick: () => share(g) }, t('lbPush'))].filter(Boolean));
    }
    /** 下拉框：自己的和推送的分两段；没有推送的就不分 */
    function groupPick(onpick) {
      const all = allGroups(), one = x => h('option', { value: x.key, selected: x.key === T.group }, x.name + newMark(x)), mine = all.filter(x => x.own).map(one), sent = all.filter(x => x.item).map(one);
      return h('select', { 'aria-label': t('groups'), class: 'groupPick', disabled: !all.length, onchange: e => onpick(e.target.value) }, h('option', { value: '', selected: !T.group }, t(all.length ? 'pickGroup' : 'noGroups')), sent.length ? [mine.length > 0 && h('optgroup', { label: t('lbMine') }, mine), h('optgroup', { label: t('lbGot') }, sent)] : mine);
    }
    /** 存好以后：期间又选了别的组就不动它，免得图上是这一组、选着的却是那一组 */
    const reShared = async (r, was) => { shared = [...shared.filter(x => x.ref !== r.ref), r]; if (T.group === was) T.group = r.ref; if (here()) drawGroups(); await loadShared(); if (here()) drawGroups(); };
    /** 选着自己能改的推送组 = 改名称和给谁看；其他 = 把现在这几条曲线推送成新的一组 */
    const share = (g, was = T.group) => !g?.item?.can_edit && real().length < T.ids.length ? A.toast(t('clNoShare'), 5000) : A.lib.share('trend', g?.item?.can_edit ? g.item : null, { names: g ? g.item?.names || { [A.code()]: g.name } : {}, data: lastBody() }, r => reShared(r, was)).catch(A.fail);
    const putShared = async x => { if (real().length < T.ids.length) throw Error(t('clNoShare')); const was = T.group; await reShared(await A.call('/library/' + x.id, { method: 'PUT', body: { rev: x.rev, data: lastBody() } }), was); };
    const delShared = async x => { if (!await A.ask(t('lbDel', { x: A.lib.say(x.names) }), t('del'), true)) return; await A.call(`/library/${x.id}?rev=${x.rev}`, { method: 'DELETE' }); sharedTurn++; /* 路上的旧名单作废 */ shared = shared.filter(y => y.id !== x.id); if (here()) drawGroups(); };
    const sortGroups = () => { groups.sort((a, b) => a.name.localeCompare(b.name, A.locale())); if (here()) drawGroups(); };
    async function putGroup(g, name, body = lastBody()) { const was = T.group, r = await A.call('/trend-groups' + (g ? '/' + g.id : ''), { method: g ? 'PUT' : 'POST', body: { ...body, name } }); groups = [...groups.filter(x => x.id !== r.id), r]; if (T.group === was) T.group = 'p:' + r.id; sortGroups(); }
    async function delGroup(g) { if (!await A.ask(t('delGroup', { x: g.name }), t('del'), true)) return; await A.call('/trend-groups/' + g.id, { method: 'DELETE' }); groups = groups.filter(x => x.id !== g.id); sortGroups(); }
    /** 存成新组，或只改名（不动组里的点） */
    function groupForm(g) {
      const err = h('div', { class: 'err' }), name = h('input', { value: g?.name || group()?.item && group().name || '', maxLength: 60, 'aria-label': t('name'), style: 'width:100%', placeholder: t('groupHint') }); let d;
      const save = async () => { err.textContent = ''; const n = name.value.trim(); if (!n) { err.textContent = t('needName'); return false; } try { await putGroup(g, n, g ? {} : undefined); A.toast(t('saved')); } catch (e) { err.textContent = e.message; return false; } };
      d = A.dialog(t(g ? 'rename' : 'groupNew'), h('div', {}, name, err), [[t('cancel'), '', null], [t('save'), 'primary kb-save', save]]);
      if (!A.kb.desk) name.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); d.querySelector('.foot .primary').click(); } }; /* 电脑上由 keys.js 管 */ name.focus();
    }
    const csvBtn = h('button', { disabled: true, onclick: () => csv().catch(A.fail) }, t('csv'));
    v.append(box, h('div', { class: 'row gap' }, add, several, btns, h('span', { class: 'row' }, from, '–', to, h('button', { onclick: () => { const a = new Date(from.value).getTime(), b = new Date(to.value).getTime(); if (!(a < b)) { A.toast(t('badRange')); return; } plot.show({ start: a, end: b }); } }, t('show'))), h('span', { class: 'grow' }), info, A.meta.can_export && csvBtn), h('div', { class: 'gap row' }, chips), h('p', { class: 'muted twHow' }, t('twHow')), plot.el);
    async function csv() { const { got } = plot; if (!got) return; if (real().length < T.ids.length) A.toast(t('clNoCsv'), 5000); const [a, b] = plot.range(), r = await A.call(`/export.csv?points=${real()}&start=${Math.round(a)}&end=${Math.round(b)}&step=${got.step}`, { raw: true, slow: true }); await A.download(`WinCC_${A.stamp()}.csv`, await r.blob()); } // 导出看得见的这一段
    function heads() { drawGroups(); chips.replaceChildren(...T.ids.map(id => h('span', { class: 'chip' }, A.pshow(A.byId.get(id)), h('button', { 'aria-label': t('del') + ' ' + A.name(A.byId.get(id)), onclick: () => A.kb.after(chips, () => setIds(T.ids.filter(x => x !== id)), add) }, '×')))); }
    A.cleanup = () => { plot.destroy(); if (lastTimer) saveLast(); }; A.onPoints = () => { T.ids = T.ids.filter(i => A.byId.has(i)); heads(); plot.ids = T.ids; plot.rebuild(); plot.load(); }; A.onLive = plot.live;
    loadShared().then(() => { if (here()) drawGroups(); }).catch(() => { /* 取不到推送的，不挡着看曲线 */ });
    if (ids) saveSoon();
    heads(); await (T.follow || T.start == null ? plot.load() : plot.show({ start: T.start, end: T.end }));
  };

  // ---- 报警记录 ----
  // 三页：WinCC 当前故障、故障历史、本系统的超限和断线。没接 WinCC 故障消息时先看后一页
  let evTab = null;
  A.pages.events = async (v, arg, here) => {
    if (arg) evTab = arg; const F = A.faults, tab = evTab || (F.used() ? 'now' : 'own'), KEYS = ['now', 'hist', 'own', 'anom'], box = h('div'); let stop = null, turn = 0;
    const btns = KEYS.map(k => h('button', { role: 'tab', type: 'button', onclick: () => pick(k) }, t('ev_' + k)));
    async function pick(k, first) {
      stop?.(); stop = null; if (!first) evTab = k; const mine = ++turn; btns.forEach((b, i) => { b.setAttribute('aria-selected', String(KEYS[i] === k)); b.tabIndex = KEYS[i] === k ? 0 : -1; }); box.replaceChildren();
      const ok = () => here() && mine === turn;
      if (k === 'now') { if (F.used()) stop = F.now(box); else { box.append(h('div', { class: 'empty' }, t('fNone'))); const wait = F.onLive = () => { if (F.used()) pick('now', first); }; stop = () => { if (F.onLive === wait) F.onLive = null; }; } } else if (k === 'hist') stop = F.history(box, ok); else try { await (k === 'anom' ? anomalies : own)(box, ok); } catch (e) { if (ok()) box.replaceChildren(h('div', { class: 'empty' }, t('failed', { x: e.message }), h('div', { class: 'row' }, h('button', { onclick: () => pick(k) }, t('retry'))))); }
    }
    v.append(h('div', { class: 'pnTabs', role: 'tablist', onkeydown: e => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (!d) return; e.preventDefault(); const i = (btns.indexOf(document.activeElement) + d + KEYS.length) % KEYS.length; pick(KEYS[i]); btns[i].focus(); } }, btns), box);
    A.cleanup = () => { turn++; stop?.(); }; await pick(tab, true);
  };
  async function own(v, here) {
    let rows = await A.call('/events?limit=200'); if (!here()) return;
    if (A.meta.is_admin) v.append(h('div', { class: 'row gap' }, h('button', { onclick: () => A.go('settings', 'bots') }, t('botsBtn'))));
    const box = h('div'), draw = () => box.replaceChildren(!rows.length ? h('div', { class: 'empty' }, t('noEvents')) : h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, [t('time'), t('event'), t('name'), t('value'), t('limit'), t('lasted')].map((x, i) => h('th', { class: i > 2 ? 'num' : '' }, x)))), h('tbody', {}, rows.map(e => { const p = A.byId.get(e.point_id); return h('tr', {}, h('td', { class: 'nw' }, A.time(e.at)), h('td', {}, h('span', { class: 'pill ' + (['online', 'normal'].includes(e.kind) ? 'good' : 'bad') }, t('e_' + e.kind))), h('td', {}, p ? A.pname(p) : srcName(e.source), e.cause && h('div', { class: 'muted why' }, t('ec_' + e.cause) + (e.detail ? ' · ' + e.detail : ''))), h('td', { class: 'num' }, e.value == null ? '' : A.fmt(e.value, p)), h('td', { class: 'num' }, e.limit == null ? '' : A.fmt(e.limit, p)), h('td', { class: 'num' }, e.duration_s == null ? '' : t('nSec', { x: e.duration_s }))); }))))); v.append(box); draw();
    /* 断线的原因要恢复后才补上，开着页面也要看得到。每 30 秒看一次，没变就不动 */
    const again = async () => { if (!box.isConnected || !here()) return; if (!document.hidden) try { const got = await A.call('/events?limit=200'); if (!box.isConnected || !here()) return; if (JSON.stringify(got) !== JSON.stringify(rows)) { const at = box.firstChild?.scrollLeft; rows = got; draw(); if (at) box.firstChild.scrollLeft = at; } } catch { /* 下次再看 */ } setTimeout(again, 30000); }; setTimeout(again, 30000);
  }

  // 异常预警（试运行）：学到哪了 + 记录下来的异常；不发通知
  async function anomalies(v, here) {
    const d = await A.call('/anomalies'); if (!here()) return;
    const table = (heads, rows) => h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, heads.map(x => h('th', {}, x)))), h('tbody', {}, rows)));
    v.replaceChildren(h('p', { class: 'muted' }, t('anHint')));
    if (!d.equipment.length) v.append(h('div', { class: 'empty' }, t('anNoLinks')));
    else v.append(table([t('anEq'), t('anRun'), t('anHours'), t('anReady'), t('anCheck')], d.equipment.map(e => h('tr', {}, h('td', {}, `${e.code} ${e.names[A.code()] || e.names.zh || ''}`), h('td', {}, h('span', { class: 'pill ' + (e.has_run ? 'good' : 'bad') }, t(e.has_run ? 'anHasRun' : 'anNoRun'))), h('td', { class: 'num' }, String(e.hours)), h('td', { class: 'num' }, `${e.ready} / ${e.points}`), h('td', { style: 'white-space:normal;min-width:10em' }, (e.issues || []).map(x => { const p = A.byId.get(x.point_id); return h('div', {}, `${p ? A.pname(p) : x.point_id}：${t('an_' + x.issue)}`); }))))));
    if (!d.items.length) { v.append(h('div', { class: 'empty' }, t('anNone'))); return; }
    const mark = (r, k) => h('button', { type: 'button', 'aria-pressed': String(r.verdict === k), class: r.verdict === k ? 'primary' : '', onclick: async () => { try { const next = r.verdict === k ? '' : k; await A.call('/anomalies/' + r.id, { method: 'POST', body: { verdict: next } }); r.verdict = next; row(r); } catch (e) { A.fail(e); } } }, t('an_' + k));
    const cells = new Map(), row = r => cells.get(r.id)?.replaceChildren(...(A.meta.can_edit ? [mark(r, 'real'), mark(r, 'false')] : [r.verdict ? t('an_' + r.verdict) : '']));
    v.append(h('div', { class: 'row gap' }), table([t('time'), t('anEq'), t('name'), t('event'), t('value'), t('anRange'), t('lasted'), ''], d.items.map(r => { const p = A.byId.get(r.point_id), cell = h('td', { class: 'nw' }); cells.set(r.id, cell); return h('tr', {}, h('td', { class: 'nw' }, A.time(r.start)), h('td', {}, r.code || ''), h('td', {}, p ? A.pname(p) : ''), h('td', {}, h('span', { class: 'pill bad' }, t('an_' + r.kind))), h('td', { class: 'num' }, r.value == null ? '' : A.fmt(r.value, p)), h('td', { class: 'num nw' }, r.lo == null ? '' : `${A.fmt(r.lo, p)} ~ ${A.fmt(r.hi, p)}`), h('td', { class: 'num' }, t('nHours', { x: Math.round((r.end - r.start) / 3600000) })), cell); })));
    d.items.forEach(row);
  }

  // ---- 报表 ----
  A.pages.reports = async (v, _, here) => {
    let { rev, items: list } = await A.call('/reports'); if (!here()) return; const edit = A.meta.can_edit;
    const put = async next => { ({ rev, items: list } = await A.call('/reports', { method: 'PUT', body: { rev, items: next } })); A.toast(t('saved')); if (here()) draw(); };
    const draw = () => v.replaceChildren(...[!A.meta.feishu_ready && h('p', { class: 'muted' }, t('noFeishu')), edit && h('div', { class: 'row gap' }, h('button', { class: 'primary', onclick: () => form(null).catch(A.fail) }, t('newReport'))), !list.length && h('div', { class: 'empty' }, t('noReports')),
      ...list.map(r => h('div', { class: 'card' }, h('div', { class: 'row' }, h('b', { class: 'grow' }, r.name), h('span', { class: 'pill ' + (r.enabled ? 'good' : '') }, t(r.enabled ? 'enabled' : 'offT')), h('span', { class: 'muted' }, `${t('k_' + r.kind)} · ${r.kind === 'shift' ? t('afterShift') : r.kind === 'hourly' ? t('afterHour') : r.time}  · ${t('nPts', { x: r.point_ids.length })}${r.feishu ? ' · ' + t('toFeishu') : ''}${r.ai ? ' · AI' : ''}`)),
        h('div', { class: 'row', style: 'margin-top:8px' }, h('button', { onclick: () => preview(r).catch(A.fail) }, t('preview')), edit && [h('button', { disabled: !A.meta.feishu_ready, onclick: async () => { if (await A.ask(t('sendAsk', { x: r.name }), t('sendNow'))) try { await A.call(`/reports/${r.id}/send`, { method: 'POST', signal: AbortSignal.timeout(r.ai ? 520000 : 60000) }); A.toast(t('sent')); } catch (e) { A.fail(e); } } }, t('sendNow')), h('button', { onclick: () => form(r).catch(A.fail) }, t('editR')), h('button', { onclick: () => form(r, true).catch(A.fail) }, t('rpCopy')), h('button', { class: 'danger', onclick: async () => { if (await A.ask(t('delReport', { x: r.name }), t('del'), true)) put(list.filter(x => x !== r)).catch(A.fail); } }, t('del'))])))].filter(Boolean));
    async function preview(r) {
      const d = await A.call(`/reports/${r.id}/preview`, { slow: true }), pt = x => A.byId.get(x.point_id) || { kind: x.kind, unit: x.unit };
      if (d.lines) { A.dialog(d.title, h('pre', {}, d.lines.join('\n')), [[t('close'), '', null]]); return; }
      const columns = ['name', 'arrivalRate', 'validRate', 'reportQuality', 'avg', 'min', 'max', 'last', 'runH', 'starts'];
      const num = value => h('td', { class: 'num' }, value);
      const rows = d.rows.map(x => {
        const reason = x.quality_status === 'mixed' ? [t('reportQ_missing'), t('reportQ_bad')].join(' · ') : t('reportQ_' + x.quality_status);
        const status = x.analysis_allowed ? reason : t('insufficient') + ' · ' + reason;
        const sw = x.kind === 'bool';
        return h('tr', {}, h('td', {}, x.name + (x.bits ? `（${t('rpWord')}：${x.bits.filter(([bit, inv]) => x.last != null && Boolean(Math.trunc(x.last) >> bit & 1) !== inv).map(b => b[2]).join('、') || '—'}）` : '')), num(A.pct(x.arrival_rate)), num(A.pct(x.valid_rate)),
          h('td', { style: 'white-space:normal;min-width:12em' }, h('span', { class: x.analysis_allowed ? '' : 'pill warn', style: 'white-space:normal;display:inline' }, status)),
          [x.avg, x.min, x.max].map(n => num(sw || x.bits ? '' : A.fmt(n, pt(x)))), num(A.fmt(x.last, pt(x))),
          num(sw ? x.run_hours?.toLocaleString(A.locale(), { maximumFractionDigits: 1 }) ?? '—' : ''),
          num(sw ? x.starts ?? '—' : ''));
      });
      const box = h('div', {}, h('p', { class: 'muted', style: 'margin-bottom:8px' }, `${A.time(d.start)} – ${A.time(d.end)}`),
        h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, columns.map(k =>
          h('th', { style: 'white-space:normal' }, t(k))))), h('tbody', {}, rows))));
      const out = h('div', { class: 'aiOut' }), go = h('button', { disabled: !A.meta.ai_ready, onclick: async () => {
        go.disabled = true; out.replaceChildren(h('p', { class: 'muted' }, t('aiBusy')));
        try { const a = await A.call(`/reports/${r.id}/ai`, { method: 'POST', signal: AbortSignal.timeout(260000) }); out.replaceChildren(h('b', {}, t('aiTitle')), h('p', {}, t('aiSkipped', { x: a.skipped })), a.summary && h('p', {}, a.summary), h('ul', {}, a.items.map(x => h('li', {}, x))), a.sent && h('details', {}, h('summary', {}, t('aiSent')), h('pre', {}, JSON.stringify(a.sent, null, 1)))); }
        catch { out.replaceChildren(h('p', { class: 'err' }, t('aiFail'))); } finally { go.disabled = false; }
      } }, t('aiTry'));
      if (edit) box.append(h('div', { class: 'row', style: 'margin-top:12px' }, go, h('span', { class: 'muted' }, t(A.meta.ai_ready ? 'aiHint' : 'noAi'))), out);
      A.dialog(d.title, box, [[t('close'), '', null]]).style.width = 'min(900px,96vw)';
    }
    /** 一张数据面板或流程画面上连着的全部点 */
    const screenPoints = s => [...new Set((s.data?.items || []).flatMap(i => [...['value', 'run', 'fault', 'level', 'back'].map(k => i.bind?.[k]), ...(i.vars || []).map(x => x.point)]).filter(id => id > 0 && A.byId.has(id)))]; // 报表不收计算测点
    const MAX_REPORT_NAME = 80;
    async function form(r, copy) {
      const [belts, screens, hints] = await Promise.all([A.call('/reports/belts'), A.call('/screens'), A.call('/reports/names?lang=' + A.code())]), beltName = b => b.names[A.code()] || b.names.zh || '#' + b.id;
      const o = r ? structuredClone(r) : { name: '', kind: 'daily', time: '07:30', lang: A.code(), point_ids: [], feishu: A.meta.feishu_ready, enabled: true, ai: false }, chips = h('div', { class: 'chips reportChips' }), at = h('input', { type: 'time', value: o.time, onchange: e => { o.time = e.target.value; } });
      if (copy) { delete o.id; o.name = `${o.name} (2)`.slice(0, MAX_REPORT_NAME); }
      const chip = (text, drop, extra, id) => h('span', { class: 'chip' + (extra ? ' ' + extra : ''), title: id != null && A.byId.get(id) ? A.byId.get(id).item_id : null }, extra === 'raw' ? h('button', { type: 'button', class: 'chipName', onclick: () => rename(id) }, text) : text, h('button', { type: 'button', 'aria-label': `${t('del')} ${text}`, onclick: () => A.kb.after(chips, () => { o.point_ids = o.point_ids.filter(x => !drop.includes(x)); show(); }, at) }, '×'));
      // 每小时报表里，整张皮带面板算一项（出逐小时产量），其余一个点一项
      const chosen = () => o.kind !== 'hourly' ? [] : belts.filter(b => b.point_ids.every(id => o.point_ids.includes(id))).sort((a, b) => o.point_ids.indexOf(a.point_ids[0]) - o.point_ids.indexOf(b.point_ids[0]));
      const own = p => p && (p['name_' + A.code()] || p.alias); // 和报表里取名的先后一致
      const label = id => { const p = A.byId.get(id); return p ? own(p) || hints.names[id] || p.name_zh || p.name_en || p.name_sr || p.item_id : '#' + id; };
      const unnamed = id => { const p = A.byId.get(id); return p && label(id) === p.item_id; };
      /** 认不出来的点：当场起名，记到测点上，别处也跟着有名字 */
      const rename = id => { const p = A.byId.get(id), key = 'name_' + A.code(), input = h('input', { maxLength: 200, 'aria-label': t('name'), placeholder: p.item_id }); A.dialog(t('rpName'), h('div', {}, h('p', { class: 'muted' }, p.item_id), input), [[t('cancel'), '', null], [t('save'), 'primary', async () => { const x = input.value.trim(); if (!x) { A.toast(t('needName')); return false; } try { await A.call('/points', { method: 'PUT', slow: true, body: [{ id, [key]: x }] }); await A.loadPoints(); show(); } catch (e) { A.fail(e); return false; } }]]); input.focus(); };
      const count = h('span', { class: 'muted grow' }), clear = h('button', { type: 'button', onclick: async () => { if (await A.ask(t('rpClearAsk'), t('rpClear'), true)) { o.point_ids = []; show(); } } }, t('rpClear')), warn = h('p', { class: 'muted reportWarn' });
      const show = () => {
        const list = chosen(), taken = new Set(list.flatMap(b => b.point_ids)), plain = o.point_ids.filter(id => !taken.has(id)), raw = plain.filter(unnamed).length;
        chips.replaceChildren(...list.map(b => chip(`${t('rpBelt')} · ${beltName(b)}`, b.point_ids, 'belt')), ...plain.map(id => chip(label(id) + (hints.words.includes(id) ? ` · ${t('rpWord')}` : ''), [id], unnamed(id) && 'raw', id)));
        count.textContent = o.point_ids.length ? t('rpCount', { x: o.point_ids.length }) : t('rpNone'); clear.disabled = !o.point_ids.length; warn.textContent = raw ? t('rpRaw', { x: raw }) : '';
      };
      const addIds = ids => { o.point_ids.push(...ids.filter(x => !o.point_ids.includes(x))); show(); };
      const addBelt = select([['', t(belts.length ? 'addBelt' : 'noBelt')], ...belts.map(b => [String(b.id), beltName(b)])], '', x => { const b = belts.find(y => String(y.id) === x); if (b) addIds(b.point_ids); addBelt.value = ''; }, { 'aria-label': t('addBelt') });
      const withPoints = screens.filter(s => screenPoints(s).length), group = panel => withPoints.filter(s => !!s.data?.panel === panel);
      const addScreen = h('select', { 'aria-label': t('rpAddScreen'), onchange: e => { const s = withPoints.find(x => String(x.id) === e.target.value); if (s) addIds(screenPoints(s)); e.target.value = ''; } }, h('option', { value: '' }, t('rpAddScreen')),
        [[true, 'rpPanels'], [false, 'flow']].map(([panel, k]) => group(panel).length > 0 && h('optgroup', { label: t(k) }, group(panel).map(s => h('option', { value: String(s.id) }, `${A.disp.title(s)} · ${screenPoints(s).length}`)))));
      const many = { have: () => o.point_ids, add: addIds }, several = A.manyButton(many), pointPick = A.picker(null, id => { if (id != null) addIds([id]); }, { many, clear: true, placeholder: t('addPoint') });
      const hint = h('p', { class: 'muted reportHint' });
      // 换频率不清已经选好的点
      const kind = () => { const hourly = o.kind === 'hourly'; addBelt.hidden = !hourly; hint.textContent = t('rpHint_' + o.kind); show(); const ai = at.closest('.form').querySelector('[data-ai]'); at.disabled = hourly || o.kind === 'shift'; ai.disabled = hourly; if (hourly) ai.checked = o.ai = false; };
      const chk = (k, l) => [h('span'), h('label', { class: 'check' }, h('input', { type: 'checkbox', 'data-ai': k === 'ai' ? '1' : null, checked: o[k], onchange: e => { o[k] = e.target.checked; } }), t(l))];
      A.dialog(t(r && !copy ? 'editR' : 'newReport'), h('div', { class: 'form' }, h('label', {}, t('name')), h('input', { value: o.name, maxLength: MAX_REPORT_NAME, 'aria-label': t('name'), oninput: e => { o.name = e.target.value.trim(); } }), h('label', {}, t('kind')), select(['hourly', 'shift', 'daily', 'weekly', 'monthly'].map(k => [k, t('k_' + k)]), o.kind, x => { o.kind = x; kind(); }, { 'aria-label': t('kind') }), h('span'), hint, h('label', {}, t('sendAt')), at, h('label', {}, t('lang')), select([['zh', '中文'], ['sr', 'Srpski'], ['en', 'English']], o.lang, x => { o.lang = x; }, { 'aria-label': t('lang') }), h('label', {}, t('points')), h('div', { class: 'pickLine' }, pointPick, several, addScreen, addBelt), h('span'), h('div', {}, h('div', { class: 'row' }, count, clear), chips, warn), chk('feishu', 'toFeishu'), chk('ai', 'aiAdd'), h('span'), h('p', { class: 'muted' }, t('aiHint')), chk('enabled', 'enabled')),
        [[t('cancel'), '', null], [t('save'), 'primary kb-ctrl', async () => { if (!o.name) { A.toast(t('needName')); return false; } if (!o.point_ids.length) { A.toast(t('needPoints')); return false; } await put(r && !copy ? list.map(x => x === r ? o : x) : [...list, o]); }]]); kind();
    }
    draw();
  };

  // ---- 设置（管理员） ----
  const size = b => { if (b == null) return '—'; const g = b / 2 ** 30; return g >= 1 ? g.toLocaleString(A.locale(), { maximumFractionDigits: 1 }) + ' GB' : (b / 2 ** 20).toLocaleString(A.locale(), { maximumFractionDigits: 0 }) + ' MB'; };
  A.pages.settings = async (v, arg, here) => {
    const multi = A.meta.multi_plant;
    const [old, bots0] = await Promise.all([A.call('/settings', { slow: true }), A.call('/bots')]); if (!here()) return; const o = structuredClone(old), src = h('tbody');
    const num = (k, min, max) => A.number(o[k], x => { o[k] = x; }, { id: 's_' + k, min, max, int: true, required: true }), row = (l, el) => [h('label', { htmlFor: el.id }, t(l)), el];
    /** 为什么没数据：每 5 秒问一次接收服务。只写已保存的来源 */
    let diag = [], diagBad = false; const diagRows = new Map(), WARN = ['disabled', 'no_key'];
    const diagRow = s => { if (!old.sources.some(x => x.code === s.code)) return null; const c = h('td', { colSpan: 6, class: 'diag' }); diagRows.set(s.code, c); return h('tr', { class: 'diagRow' }, c); };
    function fillDiag() {
      for (const [code, c] of diagRows) {
        const d = diag.find(x => x.code === code), r = d?.reason; if (diagBad || !d) { c.key = ''; c.replaceChildren(h('div', {}, diagBad ? t('dg_fail') : '')); continue; }
        const text = !r ? t('dg_ok', { x: A.time(d.last_at) }) + ' · ' + (d.service && d.receiver_at - d.service.at < 180000 ? t('dgSince', { v: d.service.app, x: A.time(d.service.at - d.service.up_ms) }) : t('dgNoBeat')) : t('dg_' + r, { x: d.detail || '', c: code, i: saved(code)?.allowed_ip || '', p: old.port }), key = r + text; if (c.key === key) continue; c.key = key;
        c.replaceChildren(h('div', {}, h('span', { class: 'pill ' + (!r ? 'good' : WARN.includes(r) ? 'warn' : 'bad') }, t(!r ? 'dgGood' : WARN.includes(r) ? 'dgOff' : 'dgBad')), ' ', h('span', {}, text)));
      }
    }
    async function loadDiag() { if (document.hidden) return; try { const r = await A.call('/sources/diagnostics'); if (here()) { diag = r; diagBad = false; fillDiag(); } } catch (e) { if (!here()) return; if (e.status === 403) { if (A.meta.ops_only) return A.deny(); A.meta.is_admin = false; A.go('flow'); return; } diag = []; diagBad = true; fillDiag(); } }
    const drawSrc = () => { diagRows.clear(); src.replaceChildren(...o.sources.flatMap(s => [srcRow(s), diagRow(s)]).filter(Boolean)); fillDiag(); };
    const srcRow = s => (h('tr', { class: saved(s.code) ? 'srcRow' : '' }, h('td', {}, h('b', {}, s.code)), h('td', {}, h('input', { value: s.name || '', maxLength: 60, 'aria-label': t('name'), onchange: e => { s.name = e.target.value.trim(); } })), h('td', {}, h('input', { value: s.allowed_ip || '', placeholder: '192.0.2.10', 'aria-label': t('allowedIp'), onchange: e => { s.allowed_ip = e.target.value.trim(); } })), h('td', { class: 'nw' }, h('span', { class: 'pill ' + (s.has_key ? 'good' : 'warn') }, t(s.has_key ? 'hasKey' : 'noKey')), ' ', h('button', { disabled: !old.sources.some(x => x.code === s.code), onclick: e => { const b = e.currentTarget; b.disabled = true; makeKey(s).catch(A.fail).finally(() => { b.disabled = false; }); } }, t('makeKey'))), h('td', {}, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: s.enabled, onchange: e => { s.enabled = e.target.checked; } }), t('enabled'))), h('td', {}, h('button', { class: 'danger', 'aria-label': `${t('del')} ${s.code}`, onclick: () => delSrc(s).catch(A.fail) }, t('del')))));
    const saved = c => old.sources.find(x => x.code === c);
    async function delSrc(s) { if (saved(s.code) && !await A.ask(t('delSource', { x: srcName(s.code) }), t('del'), true)) return; o.sources = o.sources.filter(x => x !== s); drawSrc(); if (saved(s.code)) A.toast(t('needSave'), 5000); }
    /** 加来源：用过的代号不给新来源用（会和旧数据混在一起），只能「恢复」 */
    function addSrc() {
      const has = c => o.sources.some(s => s.code === c), back = [...old.sources.map(s => ({ ...s })), ...old.retired_sources].filter(s => !has(s.code)), free = (old.free_codes || [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ']).find(c => !has(c) && !back.some(s => s.code === c));
      const put = s => { o.sources.push(s); o.sources.sort((a, b) => a.code < b.code ? -1 : 1); drawSrc(); }, fresh = () => put({ code: free, name: '', allowed_ip: '', enabled: true, has_key: false });
      if (!back.length) { if (free) fresh(); return; }
      let pick = back[0].code; const opts = [...back.map(s => [s.code, t('restoreSrc', { x: `${s.code}${s.name ? ' ' + s.name : ''}` })]), ...(free ? [['', t('newSrc', { x: free })]] : [])];
      A.dialog(t('addSource'), h('div', {}, select(opts, pick, x => { pick = x; }, { 'aria-label': t('addSource'), style: 'width:100%' }), h('p', { class: 'muted', style: 'margin-top:10px' }, t('restoreHint'))), [[t('cancel'), '', null], [t('ok'), 'primary', () => { const s = back.find(x => x.code === pick); if (s) put({ allowed_ip: '', enabled: true, has_key: false, ...s }); else fresh(); }]]);
    }
    async function makeKey(s) {
      if (s.has_key && !await A.ask(t('makeKeyAsk', { x: s.code }), t('makeKey'), true)) return; const { key } = await A.call(`/sources/${s.code}/key`, { method: 'POST' }); s.has_key = true; drawSrc();
      const box = h('input', { value: key, readOnly: true, class: 'tagcode', style: 'width:100%', onfocus: e => e.target.select(), 'aria-label': t('key') });
      A.dialog(`${t('key')} · ${srcName(s.code)}`, h('div', {}, h('p', { style: 'margin-bottom:10px' }, t('keyOnce')), box), [[t('copyKey'), '', async () => { box.select(); try { await navigator.clipboard.writeText(key); } catch { document.execCommand('copy'); } A.toast(t('copied')); return false; }], [t('close'), 'primary', null]]);
    }
    async function save() {
      const less = (k, a = o[k] || Infinity, b = old[k] || Infinity) => a < b; if (['sec_days', 'minute_days', 'hour_days', 'alarm_days'].some(k => less(k)) && !await A.ask(t('shorter'), t('save'), true)) return;
      const { usage, retired_sources, free_codes, ...body } = o, restore_codes = o.sources.map(s => s.code).filter(c => old.retired_sources.some(x => x.code === c)); await A.call('/settings', { method: 'PUT', slow: true, body: { ...body, restore_codes, sources: o.sources.map(({ has_key, ...s }) => s) } }); A.meta = await A.call('/meta'); await A.loadPoints(); A.toast(t('saved')); if (here()) A.go('settings');
    }
    // 额外的飞书机器人：每次改动马上保存，和上面的「保存」无关
    let bots = bots0; const botCard = h('div', { class: 'card' }), KINDS = ['limit', 'offline', 'disk'];
    const putBots = async items => {
      bots = await A.call('/bots', { method: 'PUT', body: { rev: bots.rev, plant_id: bots.plant_id, items } });
      if (here()) drawBots();
      A.toast(t('saved'));
    };
    const plain = ({ url_hint, has_secret, ...b }) => b, codes = b => b.sources.length ? b.sources.map(srcName).join(' / ') : t('allSrc');
    const drawBots = () => {
      botCard.replaceChildren(h('h2', {}, t('bots')), h('p', { class: 'muted', style: 'margin-bottom:8px' }, t(multi ? 'botScope' : 'botsHint')));
      botCard.append(
      ...(bots.items.length ? [h('div', { class: 'scroll' }, h('table', {}, h('tbody', {}, bots.items.map(b => h('tr', {}, h('td', {}, h('b', {}, b.name), h('br'), h('span', { class: 'muted' }, b.url_hint)), h('td', {}, h('span', { class: 'pill ' + (b.enabled ? 'good' : '') }, t(b.enabled ? 'enabled' : 'offT'))), h('td', { class: 'muted' }, b.kinds.length ? `${codes(b)} · ${b.kinds.map(k => t('bk_' + k)).join(' / ')}` : t('bk_none')),
        h('td', { class: 'nw right' }, h('button', { onclick: e => { const x = e.currentTarget; x.disabled = true; A.call(`/bots/${b.id}/test`, { method: 'POST', slow: true }).then(() => A.toast(t('sent'))).catch(A.fail).finally(() => { x.disabled = false; }); } }, t('botTest')), ' ', h('button', { onclick: () => botForm(b) }, t('editR')), ' ', h('button', { class: 'danger', onclick: async () => { if (await A.ask(t('delBot', { x: b.name }), t('del'), true)) putBots(bots.items.filter(x => x !== b).map(plain)).catch(A.fail); } }, t('del'))))))))] : []),
      h('div', { class: 'row', style: 'margin-top:10px' }, h('button', { disabled: bots.items.length >= 10, onclick: () => botForm(null) }, t('addBot'))));
    };
    function botForm(b) {
      const f = b ? structuredClone(plain(b)) : { name: '', enabled: true, lang: A.code(), sources: [], kinds: ['limit', 'offline'] }, err = h('div', { class: 'err' }); let url = '', secret = '', clear = false;
      const tick = (list, x, l) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: list().includes(x), onchange: e => { const a = list(); if (e.target.checked) a.push(x); else a.splice(a.indexOf(x), 1); } }), l), src = [...new Set([...bots.sources, ...f.sources])];
      const sec = h('input', { value: '', autocomplete: 'off', placeholder: b?.has_secret ? t('keepAs') : t('optional'), 'aria-label': t('botSecret'), oninput: e => { secret = e.target.value.trim(); } });
      A.dialog(t(b ? 'editR' : 'addBot'), h('div', {}, h('div', { class: 'form' }, h('label', {}, t('name')), h('input', { value: f.name, maxLength: 80, 'aria-label': t('name'), oninput: e => { f.name = e.target.value.trim(); } }),
        h('label', {}, t('botUrl')), h('input', { value: '', autocomplete: 'off', placeholder: b ? t('keepAs') + ' ' + b.url_hint : 'https://open.feishu.cn/open-apis/bot/v2/hook/…', 'aria-label': t('botUrl'), oninput: e => { url = e.target.value.trim(); } }),
        h('label', {}, t('botSecret')), sec, b?.has_secret && [h('span'), h('label', { class: 'check' }, h('input', { type: 'checkbox', onchange: e => { clear = e.target.checked; sec.disabled = clear; } }), t('botClear'))],
        h('label', {}, t('botKinds')), h('div', { class: 'row' }, KINDS.map(k => tick(() => f.kinds, k, t('bk_' + k)))), h('label', {}, t('sources')), h('div', {}, h('div', { class: 'row' }, src.map(c => tick(() => f.sources, c, srcName(c)))), h('small', { class: 'muted' }, t('botSrcHint'))),
        h('label', {}, t('lang')), select([['zh', '中文'], ['sr', 'Srpski'], ['en', 'English']], f.lang, x => { f.lang = x; }, { 'aria-label': t('lang') }), h('span'), h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: f.enabled, onchange: e => { f.enabled = e.target.checked; } }), t('enabled'))), err),
        [[t('cancel'), '', null], [t('save'), 'primary kb-ctrl', async () => {
          err.textContent = !f.name ? t('needName') : !b && !url ? t('x_webhook') : !f.kinds.length && !f.topics?.length ? t('botNoKind') : ''; if (err.textContent) return false;
          const n = { ...f, ...(url ? { url } : {}), ...(clear ? { secret: '' } : secret ? { secret } : {}) }; try { await putBots(b ? bots.items.map(x => x === b ? n : plain(x)) : [...bots.items.map(plain), n]); } catch (e) { err.textContent = e.message; return false; }
        }]]);
    }
    const u = o.usage || {}, use = (u.sec_bytes || 0) + (u.minute_bytes || 0) + (u.hour_bytes || 0);
    v.append(h('div', { class: 'card' }, h('h2', {}, t('sources')), multi && h('p', { class: 'muted' }, t('sharedSettings')), h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, [t('code'), t('name'), t('allowedIp'), t('key'), '', ''].map(x => h('th', {}, x)))), src)), h('div', { class: 'row', style: 'margin-top:10px' }, h('button', { onclick: addSrc }, t('addSource')), row('port', num('port', 1024, 65535)))),
      h('div', { class: 'card' }, h('h2', {}, t('keep')), h('div', { class: 'form' }, row('keepSec', num('sec_days', 1, 365)), row('keepMin', num('minute_days', 1, 3650)), row('keepHour', num('hour_days', 0, 36500)), row('keepAlarm', num('alarm_days', 1, 3650))), h('p', { class: 'muted' }, t('usage', { a: size(use), b: size(u.disk_free) }))),
      ...(multi ? [] : [h('div', { class: 'card' }, h('h2', {}, t('events')), h('div', { class: 'row' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: o.alarm_feishu, onchange: e => { o.alarm_feishu = e.target.checked; } }), t('alarmFeishu')), select([['zh', '中文'], ['sr', 'Srpski'], ['en', 'English']], o.alarm_lang, x => { o.alarm_lang = x; }, { 'aria-label': t('lang') })))]),
      h('div', { class: 'row gap' }, h('button', { class: 'primary', onclick: e => { const b = e.currentTarget; if (!A.valid(v)) return; b.disabled = true; save().catch(A.fail).finally(() => { b.disabled = false; }); } }, t('save'))), botCard, A.out.card(here));
    drawSrc(); drawBots(); loadDiag(); const dgTimer = setInterval(loadDiag, 5000); A.cleanup = () => clearInterval(dgTimer); if (arg === 'bots') botCard.scrollIntoView({ block: 'center' });
  };
})();
