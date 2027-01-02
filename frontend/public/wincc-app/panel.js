'use strict';
/* ===== 数据面板：一张只有读数的画面，排成表格，不画图 =====
   数据还是画面的 {w, h, items, pipes}，多一个 data.panel = 代号（小写字母、数字、横线）。信号、译文、导入导出都和流程图共用。
   items 里：frame = 分组（tab:true = 标签页），text = 文字，value = 读数，lamp = 一位信号。
   g = 所在的分组 / 标签页的 id；row、col = 在表格里的位置（第 0 行、第 0 列是表头）；unit、dec = 单位、小数位（没写就用点表的）。
   流程图上的 type:'button' 用 open = 代号打开它；单独嵌入：index.html?panel=代号&lang=sr */
(() => {
  const A = APP, { h, t } = A, P = A.panel = {}, label = o => A.texts.pick(o, 'label_'), live = new Set();
  P.KEY = /^[a-z0-9][a-z0-9-]{0,39}$/;
  P.all = () => A.flow.all().filter(s => s.data.panel);
  /** 按代号找。两张面板代号一样时不猜，当作找不到（dup 说明原因） */
  P.of = key => { const a = P.all().filter(s => s.data.panel === key); return a.length === 1 ? a[0] : undefined; };
  const why = key => t(P.all().some(s => s.data.panel === key) ? 'pnDup' : 'pnGone');
  /** 面板里有没有报警、故障（流程图上的按钮挂一个叹号） */
  P.bad = key => (P.of(key)?.data.items || []).some(i => { if (i.type !== 'value' && i.type !== 'lamp') return false; const st = A.flow.stateOf(i); return st.state === 'fault' || st.alarm; });

  /** 一个读数格。返回 [元素, 刷新函数] */
  function cell(it) {
    const tip = na => it.wait ? t('waiting') + '\n' + Object.values(it.wait).map(w => w.join(':')).join('\n') : na ? t('s_na') : '';
    if (it.type === 'lamp') {
      const i = h('i', { class: 'pnLamp' }), n = h('span'), e = h('span', { class: 'pnBit' }, i, n);
      return [e, () => { let s = A.flow.stateOf(it).state; if (s === 'free' && it.bind.fault != null) s = 'stop'; /* 只绑了故障：没有故障 = 0 */ const na = s === 'na' || s === 'free'; i.className = 'pnLamp ' + (na ? 'na' : s); n.textContent = na ? '—' : s === 'fault' ? '!' : s === 'run' ? '1' : '0'; e.title = tip(na); }];
    }
    const e = h('span', { class: 'pnNum' });
    return [e, () => { const st = A.flow.stateOf(it); e.textContent = st.text || '—'; e.className = 'pnNum' + (st.alarm ? ' alarm' : st.out ? ' out' : '') + (st.noValue || !st.text ? ' na' : ''); e.title = tip(st.noValue); }];
  }

  /** 表格里的读数没有自己的名称：用这一行、这一列的表头 */
  const nearName = (items, it) => [items.find(i => i.type === 'text' && i.g === it.g && i.row === it.row && i.col === 0), items.find(i => i.type === 'text' && i.g === it.g && i.row === 0 && i.col === it.col)].filter(Boolean).map(label).filter(Boolean).join(' · ') || t('pnNoName');
  P.nameOf = (items, it) => label(it) || nearName(items, it);
  /** 把面板画进 box，之后随实时数据自己刷新。find() 返回要画的画面（重新取过画面后还能找到新的）；focus = 要定位的那一项；onDraw = 重画时一起换标题；marks = 闪黄框提醒的那几项（不用 class：读数每 2 秒刷新会改写 class） */
  P.mount = (box, find, focus, onDraw, marks) => {
    each(() => {}); let edits = false; const m = { box, tab: null, fresh: [], draw }; live.add(m); draw(focus); if (marks) setTimeout(() => { marks = null; for (const e of box.querySelectorAll('[data-mark]')) delete e.dataset.mark; }, A.MARK_MS);
    // 双击读数（键盘：回车）弹出曲线
    const go = id => { const it = find()?.data?.items.find(i => i.id === id); if (it) A.twin.open(it, label(it) || nearName(find().data.items, it)); };
    if (!A.offline) A.kb.rove(box, '[data-go]');
    if (!A.offline && !box.twice) { box.twice = true; A.twice(box, e => e.target.closest('[data-go]')?.dataset.id, id => m.go(id)); box.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.repeat && e.target.dataset?.go) { e.preventDefault(); e.stopPropagation(); m.go(e.target.dataset.id); } }); } m.go = go; return m;
    function draw(focus) {
      const s = find(); edits = !A.offline && A.only == null && !!A.meta.can_edit; m.fresh = []; onDraw?.(s); if (!s?.data?.panel) { box.replaceChildren(h('div', { class: 'empty' }, s?.why || t('pnGone'))); return; }
      const items = s.data.items, ids = new Set(items.filter(i => i.type === 'frame').map(i => i.id)), kids = id => items.filter(i => id == null ? !ids.has(i.g) : i.g === id), tabs = kids(null).filter(i => i.type === 'frame' && i.tab);
      const up = i => { for (let n = 0; i && n < 5; n++) { if (i.tab) return i.id; i = items.find(x => x.id === i.g); } return null; };
      const want = focus && up(items.find(i => i.id === focus)); if (want) m.tab = want; if (!tabs.some(x => x.id === m.tab)) m.tab = tabs[0]?.id ?? null;
      const pick = (id, move) => { m.tab = id; draw(); if (move) box.querySelector('[role=tab][aria-selected=true]')?.focus(); };
      const bar = tabs.length > 0 && h('div', { class: 'pnTabs', role: 'tablist', onkeydown: e => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (!d) return; e.preventDefault(); pick(tabs[(tabs.findIndex(x => x.id === m.tab) + d + tabs.length) % tabs.length].id, true); } }, tabs.map(x => h('button', { role: 'tab', type: 'button', 'aria-selected': String(x.id === m.tab), tabIndex: x.id === m.tab ? 0 : -1, onclick: () => pick(x.id, true) }, label(x) || '—')));
      const top = kids(null).filter(i => !i.tab), mine = m.tab == null ? [] : kids(m.tab), groups = [...top, ...mine], loose = [top, mine].map(a => a.filter(i => i.type !== 'frame')); // 没分组的：公共的和标签页里的各排一张
      const empty = !loose.some(a => a.length) && !groups.some(i => i.type === 'frame');
      box.replaceChildren(...[bar, h('div', { class: 'pnGroups' }, loose.map(a => a.length > 0 && group(null, a)), groups.filter(i => i.type === 'frame').map(f => group(f, kids(f.id)))), empty && edits && editBtn(m.tab)].filter(Boolean));
      tick(); if (focus) { const e = box.querySelector(`[data-id="${focus}"]`); if (!marks) e?.classList.add('pnFound'); e?.scrollIntoView({ block: 'center' }); }
      for (const id of marks || []) { const e = box.querySelector(`[data-id="${id}"]`); if (e) e.dataset.mark = '1'; }
      if (marks && focus && A.kb.on) box.querySelector(`[data-id="${focus}"]`)?.focus({ preventScroll: true }); // 键盘跳过来的：焦点停在这里，不然关弹窗后会滚回第一个
    }
    function put(it) { const [e, fn] = cell(it); m.fresh.push(fn); e.dataset.id = it.id; if (!A.offline && ['value', 'run', 'fault'].some(k => A.byId.has(it.bind?.[k]))) { e.dataset.go = '1'; e.tabIndex = 0; e.setAttribute('role', 'button'); e.setAttribute('aria-label', `${label(it) || t('pnNoName')} · ${t('openTrend')}`); } return e; }
    /** 改一组的变量表，确定后直接存到画面 */
    function editBtn(gid) {
      return h('button', { type: 'button', class: 'pnEditBtn', onclick: () => { const s = find(); P.editRows(s.data, gid, async data => { await A.flow.saveData(s, data); A.toast(t('saved')); P.redraw(); }); } }, t('editVars'));
    }
    function group(f, list) {
      const grid = list.some(i => i.col != null), wide = grid && (list.some(i => i.col > 4) || list.some(i => i.type === 'text' && i.row > 0 && i.col > 0)), head = f && label(f) && h('h3', {}, label(f)), btn = edits && editBtn(f ? f.id : find().data.items.some(i => i.type === 'frame' && i.id === list[0]?.g) ? list[0].g : null);
      return h('section', { class: 'pnGroup' + (wide ? ' wide' : '') }, (head || btn) && h('div', { class: 'pnHead' }, head || h('span'), btn), grid ? table(list) : h('div', { class: 'pnRows' }, list.map(i => i.type === 'text' ? h('p', { class: 'pnNote' }, label(i)) : h('div', { class: 'pnRow' }, h('span', { class: 'pnName' }, label(i) || t('pnNoName')), put(i)))));
    }
    function table(list) {
      const at = new Map(), rows = [...new Set(list.map(i => i.row ?? 0))].sort((a, b) => a - b), cols = [...new Set(list.map(i => i.col ?? 0))].sort((a, b) => a - b);
      for (const i of list) { const k = (i.row ?? 0) + '/' + (i.col ?? 0); at.has(k) ? at.get(k).push(i) : at.set(k, [i]); } // 位置写重了也都显示，不悄悄盖掉
      const nums = new Set(list.filter(i => i.type !== 'text').map(i => i.col ?? 0)); // 数字那几列，表头也靠右
      const td = (r, c) => { const a = at.get(r + '/' + c) || [], head = r === 0 || c === 0, num = a.some(i => i.type !== 'text'); return h(head && !num ? 'th' : 'td', { class: num || (r === 0 && nums.has(c)) ? 'num' : '', }, a.map(i => i.type === 'text' ? label(i) : put(i))); };
      return h('div', { class: 'scroll' }, h('table', {}, rows.map(r => h('tr', {}, cols.map(c => td(r, c))))));
    }
    function tick() { for (const fn of m.fresh) fn(); }
  };
  const MAX_ROWS = 200, LANGS = ['zh', 'sr', 'en'];
  const sig = i => i.type === 'value' || i.type === 'lamp', bindKey = i => i.type !== 'lamp' ? 'value' : i.bind?.run != null || i.wait?.run ? 'run' : i.bind?.fault != null || i.wait?.fault ? 'fault' : 'run';
  /** 把一组拆成一行一行：没有行列号的一项一行；表格按行号，一行里每个数值列一个点 */
  function model(items, gid) {
    const frames = new Set(items.filter(i => i.type === 'frame').map(i => i.id)), list = items.filter(i => i.type !== 'frame' && (gid == null ? !frames.has(i.g) : i.g === gid));
    if (!list.some(i => i.col != null)) return { list, grid: false, cols: [null], heads: [], names: false, lines: list.map(i => ({ items: [i], name: i, cells: [sig(i) ? i : null], note: !sig(i) })) };
    const at = i => i.row ?? 0, cols = [...new Set(list.filter(sig).map(i => i.col ?? 0))].sort((a, b) => a - b); if (!cols.length) cols.push(1);
    const rows = [...new Set(list.map(at))].sort((a, b) => a - b).filter(r => r !== 0 || list.some(i => at(i) === 0 && sig(i)));
    const names = list.some(i => i.type === 'text' && (i.col ?? 0) === 0 && at(i) > 0), heads = cols.map(c => label(list.find(i => i.type === 'text' && at(i) === 0 && (i.col ?? 0) === c) || {}));
    const lines = rows.map(r => { const its = list.filter(i => at(i) === r), cells = cols.map(c => its.find(i => sig(i) && (i.col ?? 0) === c) || null), text = its.find(i => i.type === 'text' && (i.col ?? 0) === 0); return { items: its, cells, row: r, note: !cells.some(Boolean), name: text || its.find(i => sig(i) && label(i)) || (names ? null : cells.find(Boolean)) || its[0] }; });
    return { list, grid: true, cols, heads, names, lines };
  }
  /** 写回。没换过顺序：原有的内容一点不动，只去掉删了的、接上新加的；换过顺序才按新行序调行号、画布位置和先后 */
  function apply(data, m0, lines) {
    const kept = lines.filter(l => !l.fresh), moved = kept.some((l, i) => i && kept[i - 1].order > l.order) || lines.some((l, i) => l.fresh && lines.slice(i + 1).some(x => !x.fresh));
    const slot = l => ({ x: Math.min(...l.items.map(i => i.x)), y: Math.min(...l.items.map(i => i.y)) }), dropped = new Set(m0.lines.filter(o => !kept.some(l => l.order === o.order)).flatMap(o => o.items));
    const added = lines.flatMap(l => l.items).filter(i => !m0.list.includes(i));
    let row = m0.grid ? Math.max(0, ...m0.list.map(i => i.row ?? 0)) : 0;
    if (moved) {
      const old = m0.lines.map(slot), nums = m0.lines.map(l => l.row); let last = old.at(-1);
      lines.forEach((l, k) => {
        const to = old[k] || (last = { x: last?.x ?? 40, y: (last?.y ?? 20) + (Math.max(...l.items.map(i => i.h)) + 6) }), was = slot(l);
        if (m0.grid) { const n = nums[k] ?? ++row; for (const i of l.items) i.row = n; }
        for (const i of l.items) { if (m0.grid) i.y += to.y - was.y; else { i.x = to.x; i.y = to.y; } }
      });
    } else if (m0.grid) for (const l of lines) if (l.fresh) { row++; for (const i of l.items) i.row = row; }
    const mine = new Set(m0.list), all = lines.flatMap(l => l.items), heads = m0.list.filter(i => !m0.lines.some(l => l.items.includes(i))); // 表头原样留着
    if (moved) { const at = data.items.findIndex(i => mine.has(i)), rest = data.items.filter(i => !mine.has(i)); rest.splice(data.items.slice(0, Math.max(0, at)).filter(i => !mine.has(i)).length, 0, ...heads, ...all); data.items = rest; }
    else data.items = [...data.items.filter(i => !dropped.has(i)), ...added];
    const bottom = Math.max(0, ...added.map(i => i.y + i.h)); if (bottom + 20 > data.h) data.h = Math.min(6000, Math.ceil(bottom + 20));
  }
  /** 一组的变量表：添加、批量添加、上下换序、拾取、删除。onOk 拿到改过的 data（没改不调用） */
  P.editRows = (src, gid, onOk) => {
    const data = structuredClone(src), m0 = model(data.items, gid), before = JSON.stringify(data), code = A.code(), lines = m0.lines.map((l, order) => ({ ...l, order: l.order = order, items: [...l.items], cells: [...l.cells] }));
    const single = m0.cols.length === 1, box = h('div', { class: 'varTable pnRowsEdit' }), foot = [];
    const rename = (o, x) => { for (const k of LANGS) delete o['label_' + k]; if (x) o['label_' + code] = x; };
    const point = i => i.bind?.[bindKey(i)] ?? null, waiting = i => i.wait?.[bindKey(i)];
    const used = () => lines.flatMap(l => l.cells.filter(Boolean).map(point)).filter(x => x != null);
    const drop = (o, k) => { if (o.wait) { delete o.wait[k]; if (!Object.keys(o.wait).length) delete o.wait; } };
    const pickedInv = new WeakSet(); // 反转是从状态环拾取来的灯（手动设的不算）
    function setPoint(i, id) { const k = bindKey(i); i.bind ||= {}; drop(i, k); if ((i.bind[k + 'Bit'] != null || pickedInv.has(i)) && i.bind[k] !== id) { delete i.bind[k === 'fault' ? 'invF' : 'inv']; pickedInv.delete(i); } /* 跟着那一位的、拾取来的反转，换了点就不留 */ delete i.bind[k + 'Bit']; if (k === 'value') delete i.bind.mul; if (id == null) delete i.bind[k]; else i.bind[k] = id; }
    const size = type => DRAW.size(type);
    function newCell(l, n) {
      const [w, hh] = size('value'), y = Math.max(20, ...lines.flatMap(x => x.items).map(i => i.y + i.h + 6)), i = { id: A.flow.newId(), type: 'value', x: 40 + (m0.grid ? 200 + n * (w + 12) : 0), y: l.items[0]?.y ?? y, w, h: hh, bind: {}, ...(gid != null ? { g: gid } : {}), ...(m0.grid ? { col: m0.cols[n], row: l.row ?? 0 /* 已有的行照它的行号；新行确定时再编号 */ } : {}) };
      l.items.push(i); l.cells[n] = i; if (!l.name) l.name = i; return i;
    }
    function newLine() {
      const l = { items: [], cells: m0.cols.map(() => null), name: null, fresh: true }, y = Math.max(20, ...lines.flatMap(x => x.items).map(i => i.y + i.h + 6));
      if (m0.names) { const [w, hh] = size('text'); l.name = { id: A.flow.newId(), type: 'text', x: 40, y, w: Math.max(w, 180), h: hh, bind: {}, col: 0, row: 0, ...(gid != null ? { g: gid } : {}) }; l.items.push(l.name); }
      newCell(l, 0); return l;
    }
    const nameIfEmpty = (l, text) => { if (l.name && !label(l.name) && single && text) { rename(l.name, text.slice(0, 80)); return true; } return false; };
    const full = () => { if (lines.length < MAX_ROWS) return false; A.toast(t('pnFull'), 5000); return true; };
    const mover = (by, l) => h('button', { type: 'button', class: by < 0 ? 'move up' : 'move down', title: t(by < 0 ? 'moveUp' : 'moveDown'), 'aria-label': t(by < 0 ? 'moveUp' : 'moveDown'), onclick: () => { const i = lines.indexOf(l), j = i + by; if (j < 0 || j >= lines.length) return; [lines[i], lines[j]] = [lines[j], lines[i]]; const el = l.el, other = lines[i].el; box.insertBefore(el, by < 0 ? other : other.nextSibling); ends(); const b = el.querySelector(by < 0 ? '.move.up' : '.move.down'); (b.disabled ? el.querySelector('.move:not(:disabled)') : b).focus(); el.scrollIntoView({ block: 'nearest' }); } }, by < 0 ? '↑' : '↓');
    const ends = () => lines.forEach((l, i) => { l.el.querySelector('.move.up').disabled = i === 0; l.el.querySelector('.move.down').disabled = i === lines.length - 1; });
    async function pickInto(l) {
      const got = await A.flow.pickSignal(); if (!got) return;
      let n = l.cells.findIndex(i => !i || (point(i) == null && !waiting(i))); if (n < 0) n = 0;
      const i = l.cells[n] || newCell(l, n), lamp = i.type === 'lamp', k = bindKey(i);
      setPoint(i, got.point ?? null); if (got.point == null && got.wait) i.wait = { ...i.wait, [k]: got.wait };
      if (lamp) { if (got.bit != null) i.bind[k + 'Bit'] = got.bit; if (got.inv != null) { const x = k === 'fault' ? 'invF' : 'inv'; if (got.inv) { i.bind[x] = true; pickedInv.add(i); } else delete i.bind[x]; } /* 状态环里 0 算到位的，灯也要反过来 */ }
      else { for (const [key, v] of [['unit', got.unit], ['dec', got.dec]]) if (v != null && v !== '') i[key] = v; else delete i[key]; if (got.mul != null) i.bind.mul = got.mul; }
      if (single && l.name) { for (const x of LANGS) delete l.name['label_' + x]; Object.assign(l.name, got.names); }
      redraw(l).querySelector('input').focus();
    }
    function row(l) {
      const narrow = matchMedia('(max-width:900px)').matches, hint = k => narrow ? t(k) : '';
      const name = l.name ? h('input', { value: label(l.name), maxLength: 80, placeholder: t('varName'), 'aria-label': t('varName'), onchange: e => rename(l.name, e.target.value.trim()) }) : h('input', { placeholder: t('varName'), 'aria-label': t('varName'), maxLength: 80, onchange: e => { const i = l.cells.find(Boolean) || newCell(l, 0); l.name = i; rename(i, e.target.value.trim()); } });
      const cells = m0.cols.map((_, n) => {
        const i = l.cells[n]; if (l.note) return h('span');
        const p = A.picker(i ? point(i) : null, id => { if (id == null && !l.cells[n]) return; const c = l.cells[n] || newCell(l, n); setPoint(c, id); if (id != null && nameIfEmpty(l, A.name(A.byId.get(id)))) name.value = label(l.name); if (single) redraw(l); }, { label: m0.heads[n] || t('varPoint'), placeholder: i && waiting(i) ? t('waiting') + ' ' + waiting(i).join(':') : undefined });
        p.onmouseover = () => { p.title = p.value; }; return p;
      });
      const i = l.cells[0], extra = [];
      if (single) {
        if (i?.type === 'lamp') { const k = bindKey(i) + 'Bit', p = A.byId.get(point(i)); extra.push(p && p.kind !== 'bool' ? A.number(i.bind[k], x => { if (x == null) delete i.bind[k]; else i.bind[k] = x; }, { min: 0, max: 31, int: true, placeholder: hint('bitNo'), title: t('bitNo'), 'aria-label': t('bitNo') }) : h('span'), h('span')); }
        else if (i) extra.push(h('input', { class: 'unit', value: i.unit || '', maxLength: 20, placeholder: A.byId.get(point(i))?.unit || hint('unit'), 'aria-label': t('unit'), onchange: e => { const x = e.target.value.trim(); if (x) i.unit = x; else delete i.unit; } }), A.number(i.dec, x => { if (x == null) delete i.dec; else i.dec = x; }, { min: 0, max: 6, int: true, placeholder: hint('decimals'), 'aria-label': t('decimals') }));
        else extra.push(h('span'), h('span'));
      }
      return l.el = h('div', { class: 'varLine' + (l.note ? ' note' : '') }, name, ...cells, ...extra, h('div', { class: 'rowBtns' }, mover(-1, l), mover(1, l), h('button', { type: 'button', disabled: !!l.note, onclick: () => pickInto(l).catch(A.fail) }, t('pickVar')), h('button', { type: 'button', class: 'danger', onclick: () => { const n = lines.indexOf(l); lines.splice(n, 1); l.el.remove(); ends(); (lines[n] || lines[n - 1])?.el.querySelector('input').focus(); if (!lines.length) foot[0].focus(); } }, t('del'))));
    }
    const redraw = l => { const old = l.el, next = row(l); old.replaceWith(next); ends(); return next; };
    const addLine = l => { lines.push(l); box.append(row(l)); };
    box.style.setProperty('--n', m0.cols.length); box.classList.toggle('matrix', !single);
    box.append(h('div', { class: 'varLine varHead' }, [t('varName'), ...m0.cols.map((_, n) => m0.heads[n] || t('varPoint')), ...(single ? [t('unit'), t('decimals')] : []), ''].map(x => h('span', {}, x))), ...lines.map(row)); ends();
    foot.push(h('button', { type: 'button', onclick: () => { if (full()) return; addLine(newLine()); ends(); box.lastChild.querySelector('input').focus(); } }, t('addVar')));
    foot.push(A.manyButton({ have: used, room: () => MAX_ROWS - lines.length, add: ids => { for (const id of ids) { if (full()) break; const l = newLine(); setPoint(l.cells[0], id); if (l.name) rename(l.name, A.name(A.byId.get(id)).slice(0, 80)); addLine(l); } ends(); box.lastChild.scrollIntoView({ block: 'nearest' }); } }, 'addVars'));
    const frame = src.items.find(i => i.id === gid);
    const d = A.dialog(t('editVars') + (frame && label(frame) ? ' · ' + label(frame) : ''), h('div', {}, h('p', { class: 'muted' }, t('pnEditHint')), box, h('div', { class: 'varFoot' }, ...foot)), [[t('cancel'), '', null], [t('ok'), 'primary kb-ctrl', async () => {
      const bad = box.querySelector(':invalid'); if (bad) { bad.reportValidity(); return false; }
      const empty = l => l.fresh && !l.cells.some(i => i && (point(i) != null || waiting(i))) && !(l.name && label(l.name));
      apply(data, m0, lines.filter(l => !empty(l) && l.items.length)); if (JSON.stringify(data) !== before) await onOk(data);
    }]]); d.classList.add('wide');
  };
  let seen = null;
  const each = fn => { for (const m of live) if (m.box.isConnected) fn(m); else live.delete(m); };
  P.live = () => { if (seen !== A.pointsAt) { seen = A.pointsAt; if (!A.offline) A.flow.adopt(); } /* 等着的信号来了就接上 */ each(m => { for (const fn of m.fresh) fn(); }); };
  P.redraw = () => each(m => m.draw());

  /** 点流程图上的按钮：弹出面板 */
  P.open = key => {
    const s = P.of(key); if (!s) { A.toast(why(key), 6000); return; }
    const box = h('div', { class: 'pn' }), d = A.dialog(A.disp.title(s), box, [[t('close'), '', null]]); d.classList.add('wide', 'pnBox'); d.onkeydown = e => { if (e.key === 'Enter' && e.repeat) e.preventDefault(); }; // 按住回车打开的，别又把它关了
    P.mount(box, () => P.of(key), null, s => { if (s) d.querySelector('h2').textContent = A.disp.title(s); d.querySelector('.foot button').textContent = t('close'); }); d.querySelector('.foot button').focus();
  };
  /** 嵌到别的网页用的网址 */
  P.link = key => {
    const u = `${location.origin}${location.pathname}?panel=${key}` + (A.meta.multi_plant ? '&plant_id=' + A.meta.plant_id : ''), line = s => h('input', { readOnly: true, value: s, 'aria-label': t('pnEmbed'), onfocus: e => e.target.select() });
    A.dialog(t('pnEmbed'), h('div', { class: 'pnLink' }, h('p', { class: 'muted' }, t('pnEmbedHow')), line(u), line(`<iframe src="${u}" style="width:100%;height:480px;border:0"></iframe>`)), [[t('close'), '', null]]);
  };
  /** 单独打开 / 嵌入：只有面板，没有标签栏 */
  P.alone = async (v, key) => {
    document.documentElement.classList.add('alone'); await A.flow.load(); if (A.denied) return; const title = h('h2'), box = h('div', { class: 'pn' });
    v.className = ''; v.replaceChildren(title, box); P.mount(box, () => P.of(key) || { why: why(key) }, null, s => { title.textContent = s.data ? A.disp.title(s) : ''; document.title = title.textContent || t('title'); }); A.relang = A.onTexts = P.redraw;
  };
})();
