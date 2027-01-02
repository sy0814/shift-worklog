'use strict';
/* ===== 框架：登录凭据、取数、三语、标签页、弹窗 =====
   嵌在 views/Wincc.vue 的 iframe 里，也能单独打开（同一个网址下用同一份登录）。
   下载的离线快照：数据写在 <script id="offlineData"> 里，不联网。 */
const APP = (() => {
  const CODES = ['zh', 'sr', 'en'], LOC = ['zh-CN', 'sr-Latn-RS', 'en-GB'];
  const q = new URLSearchParams(location.search), off = document.getElementById('offlineData');
  const A = { lang: Math.max(0, CODES.indexOf(q.get('lang') || localStorageGet('lang'))), offline: off ? JSON.parse(off.textContent) : null, only: q.get('panel'), /* 只显示这一个数据面板 */
    meta: null, points: [], calcs: [], /* 计算测点，编号是负数；单独放，只有画面、面板、曲线用（calc.js） */ byId: new Map(), live: { now: 0, sources: [], values: {} }, newest: {}, lost: false, tab: 'flow', pages: {}, leave: null, onLive: null };
  function localStorageGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
  if (A.offline) A.lang = A.offline.lang;
  const $ = s => document.querySelector(s);
  /** 建元素：h('div', {class:'x', onclick:fn}, 子元素…)；文字一律走 textContent，不拼 HTML */
  function h(tag, props = {}, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) { if (v == null || v === false) continue; if (k.startsWith('on')) e[k] = v; else if (k in e && k !== 'list' && k !== 'form') e[k] = v; else e.setAttribute(k === 'class' ? 'class' : k, v === true ? '' : v); if (k === 'class') e.className = v; }
    e.append(...kids.flat().filter(x => x != null && x !== false)); return e;
  }
  const t = (k, v = {}) => ((A.meta?.multi_plant && TXT['plant_' + k] || TXT[k])?.[A.lang] ?? k).replace(/\{(\w)\}/g, (_, n) => v[n] ?? '');
  const locale = () => LOC[A.lang], code = () => CODES[A.lang];

  /** 服务器的错误文字 → 三语。没列出的 409 一律当「别人刚改过」 */
  const ERRORS = [[/^invalid wincc calc$/, 'clBad'], [/^too many wincc calcs$/, 'clMany'], [/^wincc calc (was changed|not found)/, 'changed'], [/^wincc calc is in use/, 'clInUse'], [/^wincc calc points must share one source/, 'clOneSource'], [/^wincc calc is busy/, 'clBusy'], [/^invalid wincc excel file$/, 'plcTBadFile'], [/^wincc excel file too large$/, 'plcTBig'], [/^wincc excel too many rows$/, 'plcTRows'], [/^invalid wincc plc fields$/, 'plcTBadField'], [/^invalid library item$/, 'lib_bad'], [/^too many library items$/, 'lib_many'], [/^library item (was changed|not found)$/, 'changed'], [/^backtest is busy$/, 'lib_busy'], [/^invalid process sample$/, 'process_sample'], [/^invalid health setup$/, 'health_bad'], [/^health point not linked to this equipment$/, 'health_link'], [/^health point type does not fit$/, 'health_type'], [/^health point used twice$/, 'health_twice'], [/^health monitoring is off$/, 'health_off'], [/^plant is not enabled for business records/, 'notActive'], [/^choose a plant and reload/, 'botReload'], [/^plant not found/, 'changed'], [/^wincc view settings were changed/, 'dsConflict'], [/^too many wincc output/, 'ouMany'], [/^invalid wincc push url/, 'ouBadHost'], [/^wincc screen was changed/, 'conflict'], [/^wincc part is in use/, 'pInUse'], [/^wincc part (was changed|not found)/, 'changed'], [/^too many wincc parts/, 'pMany'], [/^invalid wincc part/, 'pInvalid'], [/^feishu is not configured/, 'noFeishu'], [/^wincc report has no active points/, 'rpEmpty'], [/^feishu: some bots failed: (.+)/, 'x_feishuPart'], [/^feishu: delivery failed/, 'x_feishu'], [/^invalid feishu webhook/, 'x_webhook'], [/^too many wincc bots/, 'x_bots'], [/^wincc (bot|screen|source|text) not found|^invalid wincc (bot|source)|^duplicate wincc source/, 'changed'], [/^wincc source code is retired/, 'x_retired'], [/^wincc point source is retired/, 'x_retired'], [/^duplicate wincc trend group/, 'x_groupDup'], [/^too many wincc trend groups/, 'x_groupMany'], [/^wincc (trend group|point) not found/, 'changed'], [/^invalid wincc alarm delay/, 'x_delay'], [/^wincc low limit must be below/, 'x_lohi'], [/^wincc alarm requires a limit/, 'x_nolimit'], [/^wincc screen html exceeds/, 'bgBig'], [/^invalid wincc screen html/, 'bgRead']];
  /** 登录的是谁（令牌里的账号）。别的标签页换了账号，这里就整页重来，不把前一个人选的点存到后一个人名下 */
  const who = () => { const k = localStorageGet('token') || ''; try { return String(JSON.parse(atob(k.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).sub); } catch { return k; } };
  let me = null;
  function url(path) {
    const pid = q.get('plant_id') || A.meta?.plant_id;
    return '/api/wincc' + path + (pid ? (path.includes('?') ? '&' : '?') + 'plant_id=' + encodeURIComponent(pid) : '');
  }
  async function call(path, opt = {}) {
    if (A.offline) throw Error('offline');
    const now = who(); me ??= now; if (now && me && now !== me) { location.reload(); throw Error(t('changed')); }
    const headers = { Authorization: 'Bearer ' + (localStorageGet('token') || '') };
    if (opt.body && !(opt.body instanceof FormData)) { headers['Content-Type'] = 'application/json'; opt = { ...opt, body: JSON.stringify(opt.body) }; }
    let r; try { r = await fetch(url(path), { signal: AbortSignal.timeout(opt.slow ? 150000 : 8000), ...opt, headers, cache: 'no-store' }); } catch { throw Error(t('netErr')); }
    if (r.ok) return opt.raw ? r : r.status === 204 ? null : r.json();
    if (r.status === 401) { if (parent !== window) parent.postMessage({ type: 'topology-auth' }, location.origin); else location.href = '/login?next=/wincc'; }
    let d = ''; try { d = (await r.json()).detail; } catch { /* 不是 JSON */ }
    const own = ERRORS.find(x => typeof d === 'string' && x[0].test(d)), text = r.status === 403 ? t('noPerm') : own ? t(own[1], { x: own[0].exec(d)[1] }) : r.status === 409 ? t('changed') : typeof d === 'string' && d ? d : 'HTTP ' + r.status;
    throw Object.assign(Error(text), { status: r.status });
  }
  const fail = e => toast(t('failed', { x: e.message }), 6000);
  let toastT; function toast(s, ms = 2500) { const e = $('#toast'); e.textContent = s; e.classList.add('show'); clearTimeout(toastT); toastT = setTimeout(() => e.classList.remove('show'), ms); }

  // ---- 显示用 ----
  const name = o => o ? ((o.data && A.texts ? A.texts.pick(o, 'name_') : '') /* 画面名称也自动翻译 */ || o['name_' + code()] || o.name_zh || o.name_en || o.name_sr || o.alias || o.item_id || o.name || '') : '';
  const pname = p => { const n = name(p); if (p.calc) return `${n}（${t('clTag')}）`; return n === p.item_id ? n : `${n}（${p.item_id}）`; };
  /** 看的时候测点叫什么（「显示设置」里选备注名、位号或两者）；选点、改点仍用 name / pname */
  const pshow = p => { const how = A.disp.get('point_name'); return p.calc ? name(p) : how === 'tag' ? p.item_id : how === 'both' ? pname(p) : name(p); };
  /** 选点用：带来源代号，两台 WinCC 位号相同也分得清 */
  const pkey = p => `${pname(p)} · ${p.source}`;
  function fmt(v, p, unit = true) {
    if (v == null) return '—';
    if (p?.kind === 'bool') return t(p.calc ? (v >= .5 ? 'clYes' : 'clNo') : v >= .5 ? 'onT' : 'offT');
    const d = p?.decimals ?? (Math.abs(v) >= 100 ? 1 : 2);
    return v.toLocaleString(locale(), { minimumFractionDigits: p?.decimals ?? 0, maximumFractionDigits: d }) + (unit && p?.unit && A.disp.get('show_unit') ? ' ' + p.unit : '');
  }
  const time = ms => ms ? new Date(ms).toLocaleString(locale(), { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) : '—';
  const pct = x => x == null ? '—' : (Math.floor(x * 1000) / 10).toLocaleString(locale()) + '%'; // 往下取：不到 100% 不写成 100%
  const srcOf = c => A.live.sources.find(s => s.code === c);
  /** 一个点现在的值：断线、质量不好时 fresh = false，旧值不当真 */
  function now(id) {
    const p = A.byId.get(id), got = A.live.values[id], v = p?.active === false || (p?.calc && got && got[3] !== p.content_rev) /* 数和定义不是同一版算法 */ ? null : got, s = p && srcOf(p.source);
    const q = v ? v[1] : null, good = q != null && (q & 192) === 192 && v[0] != null, on = !!s && s.state === 'online' && !A.lost && (A.newest[p.source] - (v?.[2] ?? 0)) <= Math.max(5000, 3 * (s.period_ms || 1000)); // 来源在线、这个点却不再更新（采集端删掉了）也不算新
    return { p, v: v ? v[0] : null, q, at: v ? v[2] : null, good, fresh: good && on, over: good && on && A.live.alarms?.[id] || null, // 已经报警：'hi' / 'lo'，持续够了时间由接收端判定
      out: !good || !on || p.kind === 'bool' ? null : p.hi != null && v[0] > p.hi ? 'hi' : p.lo != null && v[0] < p.lo ? 'lo' : null }; // 此刻越过界限（可能还没到报警时间）
  }

  // ---- 弹窗 ----
  /** dialog(标题, 内容, [[文字, class, 函数返回 false 就不关]…]) */
  function dialog(title, body, buttons) {
    const d = h('dialog', {}, h('h2', {}, title), body), foot = h('div', { class: 'foot' });
    for (const [text, cls, fn] of buttons) foot.append(h('button', { class: cls, type: 'button', onclick: async e => { const b = e.currentTarget; b.disabled = true; try { if (!fn || await fn() !== false) d.close(); } catch (x) { fail(x); } finally { b.disabled = false; } } }, text));
    d.append(foot); d.onclose = () => d.remove(); document.body.append(d); d.showModal(); return d;
  }
  /** 确认框：危险操作先停在「取消」 */
  const ask = (text, okText, danger) => new Promise(res => {
    let v = false; const d = dialog(t('title'), h('p', {}, text), [[t('cancel'), '', () => {}], [okText || t('ok'), danger ? 'danger' : 'primary', () => { v = true; }]]);
    d.addEventListener('close', () => res(v)); d.querySelectorAll('.foot button')[danger ? 0 : 1].focus();
  });
  /** 导出、导入以前先问服务器：核对权限并留痕（/api/transfers），没有权限会抛错 */
  const transfer = kind => call('/../transfers', { method: 'POST', body: { kind } });
  /** 存文件。安卓 App 里没存成会抛错：先备份再删除、覆盖的地方一定要 await */
  async function download(nameText, data, type) { const b = data instanceof Blob ? data : new Blob([data], { type }); let save; try { save = window.top.__wrSave; } catch { /* 被别的网站嵌着 */ } if (save) return save(b, nameText); if (/WorkRecordApp\//.test(navigator.userAgent)) throw Error(t('appSave')); const u = URL.createObjectURL(b), a = h('a', { href: u, download: nameText }); document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(u), 10000); }
  const stamp = () => { const d = new Date(), z = n => String(n).padStart(2, '0'); return `${d.getFullYear()}${z(d.getMonth() + 1)}${z(d.getDate())}_${z(d.getHours())}${z(d.getMinutes())}`; };

  /** 数字输入：小数点、小数逗号都认（塞语用逗号）；写不对就标红、不保存。onnum(数 或 null) */
  function number(value, onnum, { min = -Infinity, max = Infinity, int = false, required = false, ...more } = {}) {
    const box = h('input', { type: 'text', inputMode: 'decimal', autocomplete: 'off', value: value ?? '', ...more });
    if (value != null) box.value = String(value).replace('.', A.lang === 1 ? ',' : '.');
    box.oninput = () => box.setCustomValidity('');
    box.onchange = () => { const s = box.value.trim().replace(',', '.'), n = s === '' ? null : /^-?\d+(\.\d+)?$/.test(s) ? +s : NaN, bad = n === null ? required : !(n >= min && n <= max) || (int && !Number.isInteger(n)); box.setCustomValidity(bad ? t('badNumber') : ''); if (bad) box.reportValidity(); else onnum(n); };
    return box;
  }
  /** 保存前：里面所有数字、选点框都检查一遍 */
  const valid = el => { for (const i of el.querySelectorAll('input')) { if (i.inputMode === 'decimal') i.onchange(); if (!i.reportValidity()) return false; } return true; };

  // ---- 选点：输入框 + 候选；onpick(点id 或 null) ----
  /** 能选来用的点：没停用、来源没删 */
  const usable = p => p.active && !p.source_deleted;
  /** 能选的点：opt.all = 已删来源的也算；opt.calc = 这个地方能用计算测点（编号是负数，报表、报警、输出这些不行） */
  const poolOf = opt => [...(opt.all ? A.points : A.points.filter(usable)), ...(opt.calc ? A.calcs.filter(usable) : [])].filter(opt.only || (() => true));
  const TOUCH = matchMedia('(pointer: coarse)'); // 手机、平板：点选点框直接开整屏的选点窗口，不弹小下拉
  const hay = p => [pkey(p), p.name_zh, p.name_sr, p.name_en, p.alias].join(' ').toLowerCase();
  /** 空格隔开的几个词都要对上 */
  const matching = (list, q) => { const words = q.toLowerCase().split(/\s+/).filter(Boolean); return words.length ? list.filter(p => { const s = hay(p); return words.every(w => s.includes(w)); }) : list; };
  const reading = p => { const n = now(p.id); return n.fresh ? fmt(n.v, n.p) : '—'; };
  /** 输入框下面的下拉列表。list(输过字没有) 返回 { items: [{ label, sub, value }], note }；鼠标点，或上下键加回车选 */
  function dropMenu(input, list, choose, cls) {
    let pop = null, at = -1, typed = false;
    const items = () => [...pop.querySelectorAll('button')];
    const mark = () => items().forEach((x, i) => { x.classList.toggle('on', i === at); if (i === at) x.scrollIntoView({ block: 'nearest' }); });
    const place = () => { const r = input.getBoundingClientRect(), below = innerHeight - r.bottom - 8, up = below < 200 && r.top > below;
      Object.assign(pop.style, { left: Math.max(4, Math.min(r.left, innerWidth - pop.offsetWidth - 4)) + 'px', minWidth: r.width + 'px', maxHeight: Math.min(260, up ? r.top - 8 : below) + 'px', top: up ? '' : r.bottom + 2 + 'px', bottom: up ? innerHeight - r.top + 2 + 'px' : '' }); };
    const close = () => { pop?.remove(); pop = null; at = -1; typed = false; document.removeEventListener('scroll', place, true); };
    const take = v => { close(); choose(v); };
    const fill = () => { const got = list(typed); at = typed && got.items.length ? 0 : -1;
      pop.replaceChildren(...got.items.map(x => h('button', { type: 'button', tabIndex: -1, onmousedown: e => { e.preventDefault(); take(x.value); } }, h('span', {}, x.label), x.sub && h('small', {}, x.sub))), ...(got.note ? [h('p', { class: 'muted' }, got.note)] : [])); place(); mark(); };
    const open = () => { if (pop) return; pop = h('div', { class: 'unitPop ' + (cls || ''), onmousedown: e => e.preventDefault() }); (input.closest('dialog') || document.body).append(pop); document.addEventListener('scroll', place, true); fill(); };
    const before = input.oninput;
    input.oninput = e => { before?.call(input, e); if (!input.isConnected) { close(); return; } /* 选上以后这一片重画了 */ if (document.activeElement !== input) return; typed = true; if (pop) fill(); else open(); };
    input.onfocus = () => { input.select(); open(); }; input.onclick = open; input.onblur = close;
    input.onkeydown = e => {
      if (e.key === 'Escape' && pop) { e.preventDefault(); e.stopPropagation(); close(); }
      else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); open(); const n = items().length; if (!n) return; at = (at + (e.key === 'ArrowDown' ? 1 : at < 0 ? 0 : -1) + n) % n; mark(); }
      else if (e.key === 'Enter' && pop && at >= 0) { e.preventDefault(); e.stopPropagation(); items()[at].dispatchEvent(new MouseEvent('mousedown', { cancelable: true })); }
      else if (e.key === 'Tab') close();
    };
  }
  const MAX_FOUND = 50, MAX_ROWS = 200;
  /** 选一个点的框。opt.all = 已删来源的点也能选（查历史曲线）；opt.many = 这个地方能连多个（见 choose），手机上点框就开多选 */
  function picker(id, onpick, opt = {}) {
    const pool = () => poolOf(opt), from = { all: opt.all, calc: opt.calc, only: opt.only };
    const box = h('input', { class: 'pick', value: id && A.byId.has(id) ? pkey(A.byId.get(id)) : '', placeholder: opt.placeholder || t('pickPoint'), 'aria-label': opt.label || t('pickPoint'), autocomplete: 'off' });
    let many = false; const find = s => { const k = s.trim().toLowerCase(); if (!k) return null; const only = f => { const m = pool().filter(f); if (m.length > 1) many = true; return m.length === 1 ? m[0] : undefined; }; many = false; return only(p => pkey(p).toLowerCase() === k) || only(p => [p.item_id, name(p), pname(p)].some(x => x.toLowerCase() === k)); };
    box.onchange = () => { const p = find(box.value); box.setCustomValidity(p === undefined ? t(many ? 'whichSource' : 'badPoint') : ''); if (p === undefined) { box.reportValidity(); return; } onpick(p ? p.id : null); if (opt.clear) box.value = ''; };
    box.oninput = () => { box.setCustomValidity(''); if (pool().some(p => pkey(p) === box.value)) box.onchange(); };
    const take = v => { box.value = v; box.onchange(); };
    if (TOUCH.matches) {
      box.readOnly = true;
      box.onclick = () => choose(opt.many ? { ...from, ...opt.many } : { ...from, single: true, clearable: !!box.value, add: ids => take(ids.length ? pkey(A.byId.get(ids[0])) : '') });
      box.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); box.onclick(); } };
    } else dropMenu(box, typed => {
      const found = matching(pool(), typed ? box.value : '');
      return { items: found.slice(0, MAX_FOUND).map(p => ({ label: pkey(p), sub: reading(p), value: pkey(p) })), note: !found.length ? t('noPoints') : found.length > MAX_FOUND ? t('morePoints', { x: found.length - MAX_FOUND }) : '' };
    }, take, 'points');
    return box;
  }
  /** 选点窗口：搜索、按来源筛选；多选时勾选、全选搜到的。
      o = { add(ids), have(): 已经连上的点, room(): 还能加几个, max: 连同已有最多几个, all, single, clearable } */
  function choose(o) {
    const pool = poolOf(o), had = new Set(o.have?.() || []), picked = new Set();
    const room = () => o.room ? o.room() : o.max ? o.max - had.size : Infinity, full = () => picked.size >= room();
    const codes = [...new Set(pool.map(p => p.source))];
    let found = pool, onlyPicked = false;
    const search = h('input', { type: 'search', placeholder: t('search'), 'aria-label': t('search'), oninput: () => draw() });
    const src = codes.length > 1 && h('select', { 'aria-label': t('sources'), onchange: () => draw() }, h('option', { value: '' }, t('allSrc')), codes.map(c => h('option', { value: c }, A.meta.sources.find(s => s.code === c)?.name || t('source', { x: c }))));
    const all = h('input', { type: 'checkbox', onchange: e => { const on = e.target.checked; let left = false; for (const p of found) { if (had.has(p.id)) continue; if (!on) picked.delete(p.id); else if (!picked.has(p.id)) { if (full()) left = true; else picked.add(p.id); } } if (left) toast(t('chooseMax', { x: room() }), 4000); draw(); } }), allText = h('span'), count = h('b', { class: 'chCount' });
    const list = h('div', { class: 'chList' }), note = h('p', { class: 'muted chNote' });
    const mark = () => {
      const open = found.filter(p => !had.has(p.id)), on = open.filter(p => picked.has(p.id)).length;
      all.checked = on > 0 && on === open.length; all.indeterminate = on > 0 && on < open.length; all.disabled = !open.length;
      allText.textContent = t('selectFound', { x: open.length }); count.textContent = t('pickedN', { x: picked.size });
      const ok = !o.single && d?.querySelector('.foot .primary'); if (ok) { ok.disabled = !picked.size; ok.textContent = t('addN', { x: picked.size }); }
    };
    const rowFor = p => {
      const text = [h('span', { class: 'chName' }, pkey(p)), h('small', {}, had.has(p.id) ? t('added') : reading(p))];
      if (o.single) return h('button', { type: 'button', class: 'chRow', onclick: () => { d.close(); o.add([p.id]); } }, text);
      return h('label', { class: 'chRow' }, h('input', { type: 'checkbox', checked: had.has(p.id) || picked.has(p.id), disabled: had.has(p.id), onchange: e => { if (!e.target.checked) picked.delete(p.id); else if (full()) { e.target.checked = false; toast(t('chooseMax', { x: room() }), 4000); } else picked.add(p.id); mark(); } }), text);
    };
    function draw() {
      found = matching(onlyPicked ? pool.filter(p => picked.has(p.id)) : pool, search.value).filter(p => !src || !src.value || p.source === src.value);
      list.replaceChildren(...found.slice(0, MAX_ROWS).map(rowFor)); list.scrollTop = 0;
      note.textContent = !found.length ? t('noPoints') : found.length > MAX_ROWS ? t(o.single ? 'morePoints' : 'moreChoose', { x: found.length - MAX_ROWS }) : '';
      mark();
    }
    const body = h('div', { class: 'chBody' }, h('div', { class: 'chBar' }, search, src),
      !o.single && h('div', { class: 'chLine' }, h('label', { class: 'check' }, all, allText), h('label', { class: 'check' }, h('input', { type: 'checkbox', onchange: e => { onlyPicked = e.target.checked; draw(); } }), t('onlyPicked')), count),
      list, note);
    const d = dialog(t('pickPoint'), body, [[t('cancel'), '', null],
      ...(o.single ? (o.clearable ? [[t('unbind'), 'danger', () => { o.add([]); }]] : []) : [[t('addN', { x: 0 }), 'primary kb-ctrl', () => { if (picked.size) o.add(pool.filter(p => picked.has(p.id)).map(p => p.id)); }]])]);
    d.classList.add('chBox'); draw(); if (!TOUCH.matches) search.focus(); // 手机上不自动弹键盘
    return d;
  }
  /** 能连多个点的地方放的按钮 */
  const manyButton = (o, label = 'pickMany') => h('button', { type: 'button', class: 'multiPick', onclick: () => choose(o) }, t(label));
  function fillPoints() { A.byId = new Map([...A.points, ...A.calcs].map(p => [p.id, p])); }

  // ---- 顶栏 ----
  const TABS = () => A.meta.ops_only ? ['settings'] : A.offline ? ['flow', 'list'] : [...A.disp.tabs(), ...(A.meta.health ? ['health'] : []), ...(A.meta.can_edit ? ['display'] : []), ...(A.meta.is_admin ? ['settings'] : [])];
  function drawTabs() { $('#tabs').replaceChildren(...TABS().map(k => h('button', { role: 'tab', 'aria-selected': String(k === A.tab), onclick: () => go(k) }, t(k)))); document.title = t('title'); document.documentElement.lang = locale(); const kb = $('#keysBtn'); if (kb) { kb.title = t('kb'); kb.setAttribute('aria-label', t('kb')); } }
  const srcEls = new Map();
  function drawSources() {
    const box = $('#sources'), list = A.live.sources;
    if (srcEls.size !== list.length || list.some(s => !srcEls.has(s.code))) { srcEls.clear(); box.replaceChildren(...list.map(s => { const e = h('span', {}, h('i', { class: 'dot' }), h('span')); srcEls.set(s.code, e); return e; })); }
    for (const s of list) {
      const e = srcEls.get(s.code), st = A.lost ? 'lostS' : s.state, nm = A.meta.sources.find(x => x.code === s.code)?.name || t('source', { x: s.code });
      e.firstChild.className = 'dot ' + st; const text = `${nm} · ${t('st_' + st)}${!['never', 'lostS'].includes(st) ? ' · ' + pct(s.completeness) : ''}`; e.lastChild.textContent = text;
      const skew = Math.abs(s.clock_offset || 0) > 10000 && t('skew', { x: Math.round(Math.abs(s.clock_offset) / 1000) }); if (skew) e.lastChild.textContent = text + ' · ' + skew;
      e.title = [s.error, t('lastAt', { x: time(s.last_at) }), t('complete', { x: pct(s.completeness) })].filter(Boolean).join('\n');
    }
    const n = $('#notice'); n.hidden = !(A.lost || A.offline); n.textContent = A.offline ? t('htmlHint', { x: time(A.live.now) }) + (A.lost ? ' · ' + t('lost') : '') : A.lost ? t('lost') : '';
  }
  // ---- 从「用在哪」跳过去以后，能回到列表原来的地方 ----
  // A.spot = 离开时列表的样子（pages.js 记、pages.js 恢复）；只在流程图里有效，去了别的页就作废。外层页面给它压一条浏览器历史，返回键也能用
  A.spot = null;
  A.leaveList = spot => { if (!!A.spot !== !!spot && parent !== window) parent.postMessage({ type: 'wincc-back', on: !!spot }, location.origin); A.spot = spot; };
  /** 返回列表。key = 按的返回键：上面开着弹窗、曲线窗、设备信息时先只关一层 */
  A.goBack = async key => {
    if (key) { const top = [...document.querySelectorAll('dialog[open]')].pop(); if (top) { top.close(); return; } if (A.twin?.isOpen()) { A.twin.close(); return; } if (A.closeInfo?.()) return; }
    const spot = A.spot, tabs = A.offline ? ['list'] : A.disp.tabs(); if (!spot) return;
    if (tabs.includes('list')) await go('list', spot); else { const nav = A.nav; await go(tabs[0]); if (A.nav !== nav) { A.leaveList(null); document.querySelector('.backBtn')?.remove(); } } // 管理员刚把列表那一页关了
    if (!A.spot) A.twin?.close();
  };
  A.backBtn = () => A.spot && h('button', { class: 'backBtn', title: t('wuBackTip'), onclick: () => A.goBack() }, '← ' + t('wuBack'));
  A.nav = 0;
  async function go(tab, arg) {
    if (A.meta.ops_only && tab !== 'settings') return;
    if (A.leave && !await A.leave()) return;
    if (tab !== 'flow') A.leaveList(null);
    if (tab !== 'flow') A.leaveFull?.(); // 全屏只给工艺流程图
    if (tab === 'trend') A.twin?.close(); const refocus = A.kb.keep();
    A.cleanup?.(); A.cleanup = A.leave = A.onLive = A.onPoints = A.onTexts = A.closeInfo = null; A.tab = tab; drawTabs(); refocus(); const nav = ++A.nav, here = () => nav === A.nav && !A.denied, v = $('#view'); v.className = ''; v.replaceChildren();
    // here()：等服务器回答时用户已经切走了，旧页面就不能再画
    try { await A.pages[tab](v, arg, here); if (here()) refocus(); } catch (e) { if (!here()) return; v.replaceChildren(h('div', { class: 'empty' }, t('failed', { x: e.message }), h('div', { class: 'row' }, h('button', { onclick: () => go(tab, arg) }, t('retry'))))); }
  }

  const refresh = () => { newest(); drawSources(); A.tail?.(); A.twin?.live(); A.faults?.live(); /* 离线快照里没有 */ A.onLive?.(); A.panel.live(); };
  /** 看门狗：请求卡住、电脑睡眠后醒来，旧数据超过 10 秒就不再当真 */
  function watchdog() { if (!A.lost && !A.denied && A.okAt && Date.now() - A.okAt > 10000) { A.lost = true; refresh(); } }
  /** 权限被收回：清掉页面上和内存里的数据 */
  function deny() { A.leaveList(null); A.plc?.forget(); A.leaveFull?.(); A.twin?.close(); A.denied = true; A.leave = A.onLive = A.onPoints = A.relang = A.onTexts = null; A.cleanup?.(); A.cleanup = null; A.points = []; A.calcs = []; A.live = { now: 0, sources: [], values: {} }; A.forgetTail?.(); A.disp.forget(); A.faults?.clear(); A.flow.forget(); fillPoints(); srcEls.clear(); document.querySelectorAll('dialog').forEach(x => x.close()); $('#sources').replaceChildren(); $('#tabs').replaceChildren(); $('#notice').hidden = true; const v = $('#view'); v.className = ''; v.replaceChildren(h('div', { class: 'empty' }, t('noPerm'))); }

  A.deny = deny;

  // ---- 实时：2 秒一次；页面看不见时不取 ----
  let busy = false;
  async function tick() {
    if (busy || document.hidden || A.denied) return; busy = true; let again = false;
    try {
      const l = await call('/live'); if (A.denied) return; /* 等回答时权限被收回了 */ A.lost = false; A.okAt = Date.now(); A.live = l; refresh(); // 先把断线、坏质量画出来，别等下面取点表
      // 别人改了名称、单位、限值，或采集端加了点、改了类型：最多 1 分钟跟上
      const age = Date.now() - (A.pointsAt || 0); if (age > 60000 || A.calcs.some(c => c.active && l.values[c.id] && l.values[c.id][3] !== c.content_rev) || (age > 15000 && Object.keys(l.values).some(id => !A.byId.has(+id)))) { const old = JSON.stringify([A.points, A.calcs]); await loadPoints(); A.disp.renew().catch(e => { if (e.status === 403) deny(); }); /* 不等它，别耽误实时数据 */ if (JSON.stringify([A.points, A.calcs]) !== old) { again = true; A.onPoints?.(); A.twin?.redraw(); } }
    } catch (e) { if (e.status === 403) { deny(); return; } A.lost = true; again = true; } finally { busy = false; }
    if (again) refresh();
  }
  /** 每个来源最新的采样时间（采集机的钟），用来看出单个点停更 */
  function newest() { A.newest = {}; for (const [id, v] of Object.entries(A.live.values)) { const c = A.byId.get(+id)?.source; if (c) A.newest[c] = Math.max(A.newest[c] || 0, v[2]); } }
  async function loadPoints() { const ops = A.meta?.ops_only, [got, calc] = await Promise.all([ops ? A.meta.output_points : call('/points'), ops ? null : call('/calcs').catch(e => { if (e.status === 403) throw e; return null; /* 取不到就先用手上的，不挡着看数据 */ })]); if (A.denied) throw Error(t('noPerm')); A.points = got; if (calc) A.setCalcs(calc); A.pointsAt = Date.now(); fillPoints(); }
  /** 计算测点补齐测点的字段，显示、选点、曲线就能照测点用；没有报警和界限。总开关关着 = 停用 */
  A.setCalcs = r => { const old = new Map(A.calcs.map(c => [c.id, c.active + ':' + c.content_rev])); for (const c of r.items) if (old.has(c.id) && old.get(c.id) !== r.enabled + ':' + c.content_rev) A.dropTail?.(c.id); /* 关过、改过算法：曲线末尾攒着的旧值不能再接上 */ A.calcOn = r.enabled; A.calcEdit = r.can_edit; A.calcs = r.items.map(c => ({ ...c, calc: true, active: r.enabled, source_deleted: false, alias: '', lo: null, hi: null, alarm: false })); };
  /** 来源 + 位号 → 点。calc:… 是计算测点的保留位号，只认计算测点，不能接到同名的真实测点上 */
  A.byTag = (src, tag) => (/^calc:[a-z0-9]{12}$/.test(tag) ? A.calcs : A.points).find(p => p.source === src && p.item_id === tag);
  function setLang(l) { const i = CODES.indexOf(l); if (i < 0 || i === A.lang) return; A.lang = i; if (!A.meta || A.denied) return; fillPoints(); drawTabs(); srcEls.clear(); drawSources(); Promise.resolve(A.relang ? A.relang() : go(A.tab)).then(() => { A.panel.redraw(); A.twin?.redraw(); }); /* 开着的弹窗：等画面重新取完再换 */ }

  async function start() {
    const v = $('#view'); v.replaceChildren(h('div', { class: 'empty' }, t('loading')));
    try {
      if (A.offline) { A.meta = { can_edit: false, is_admin: false, ...A.offline.meta }; A.points = A.offline.points; A.calcs = A.offline.calcs || []; A.live = A.offline.live; A.lost = !!A.offline.lost; await A.disp.load(); fillPoints(); newest(); }
      else {
        A.meta = await call('/meta');
        if (A.meta.ops_only) { await loadPoints(); return go('settings'); }
        await Promise.all([loadPoints(), A.disp.load()]); await A.loadGroups(); await tick(); if (A.denied) return; setInterval(tick, 2000); setInterval(watchdog, 1000); document.addEventListener('visibilitychange', () => { watchdog(); tick(); }); }
    } catch (e) {
      // 旧的独立窗口或面板网址没带厂。全公司账号必须先选，再读画面。
      if (e.status === 409 && !q.has('plant_id')) {
        const nav = await call('/../departments').catch(() => null);
        if (nav) {
          const pick = h('select', { 'aria-label': t('botPlant'), onchange: () => { if (pick.value) { q.set('plant_id', pick.value); location.search = q.toString(); } } },
            h('option', { value: '' }, t('botPlant')), nav.plants.map(p => h('option', { value: p.id }, name(p))));
          v.replaceChildren(h('div', { class: 'empty' }, pick)); return;
        }
      }
      v.replaceChildren(h('div', { class: 'empty' }, t('failed', { x: e.message }), h('div', { class: 'row' }, h('button', { onclick: start }, t('retry'))))); return;
    }
    drawSources(); if (A.only == null) { go(A.offline ? 'flow' : A.disp.tabs()[0]); return; }
    try { await A.panel.alone(v, A.only); } catch (e) { v.replaceChildren(h('div', { class: 'empty' }, t('failed', { x: e.message }), h('div', { class: 'row' }, h('button', { onclick: () => location.reload() }, t('retry'))))); }
  }
  return Object.assign(A, { $, h, t, locale, code, url, call, fail, toast, name, pname, pshow, drawTabs, fmt, time, pct, now, dialog, ask, transfer, download, stamp, picker, choose, manyButton, dropMenu, usable, number, valid, pkey, go, deny, loadPoints, fillPoints, setLang, start, dirty: () => !!A.isDirty?.() });
})();
window.winccApp = APP; // 外层页面（views/Wincc.vue）用：换语言、离开前检查
