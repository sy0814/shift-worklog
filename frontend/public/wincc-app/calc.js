'use strict';
/* ===== 计算测点（/calcs） =====
   由几个测点算出来的量：数值，或是 / 否（与或非）。规则和定义格式见 docs/WINCC_CALC_DESIGN.md。
   这里只管点选和显示；所有计算都在服务器上，页面不自己算，免得两边结果不一样。 */
(() => {
  const A = APP, { h, t } = A;
  Object.assign(TXT, {
    clTitle: ['计算测点', 'Računske tačke', 'Calculated points'],
    clNote: ['由几个测点算出来的量，可以放到画面、数据面板和曲线上，全厂共用。不参与报警和报表。断线、坏数据时显示「—」，不当成 0，也不当成「否」。', 'Veličine izračunate iz više tačaka; mogu se staviti na šeme, panele i trendove i zajedničke su za ceo pogon. Ne koriste se za alarme ni izveštaje. Kada nema podataka prikazuje se „—”, a ne 0 ni „Ne”.', 'Values worked out from several points, for screens, panels and trends, shared by the whole plant. Not used for alarms or reports. With no data they show “—”, never 0 and never “No”.'],
    clNewNum: ['新建：算一个数', 'Nova: broj', 'New: a number'], clNewBool: ['新建：判断是 / 否', 'Nova: da / ne', 'New: yes / no'], clNone: ['还没有计算测点', 'Još nema računskih tačaka', 'No calculated points yet'],
    clHow: ['怎么算', 'Način računanja', 'How it is worked out'], clNow: ['现在', 'Sada', 'Now'], clOn: ['启用计算测点', 'Uključi računske tačke', 'Calculated points on'],
    clOffAsk: ['关掉后，所有用到计算测点的地方都显示「—」。定义都保留，随时可以再打开。', 'Kada se isključi, svuda gde se koriste računske tačke stoji „—”. Definicije ostaju i mogu se ponovo uključiti.', 'When off, every place using a calculated point shows “—”. The definitions are kept and can be turned on again.'], clTurnOff: ['关掉', 'Isključi', 'Turn off'],
    clDelAsk: ['删除计算测点「{x}」？它的历史曲线也看不到了。', 'Obrisati računsku tačku „{x}”? Više neće biti ni njenog trenda.', 'Delete the calculated point “{x}”? Its trend will no longer be available.'],
    clResult: ['结果', 'Rezultat', 'Result'], clUnfinished: ['还没填完', 'Nije popunjeno do kraja', 'Not filled in yet'], clWait: ['正在算…', 'Računa se…', 'Working it out…'],
    why_na: ['有测点没有数据，无法判断', 'neka tačka nema podatke', 'a point has no data'], why_div0: ['除数是 0', 'deljenje nulom', 'division by zero'], why_range: ['结果超出范围', 'rezultat je van opsega', 'result out of range'], why_bit: ['状态字不是整数，取不了位', 'statusna reč nije ceo broj', 'the status word is not a whole number'],
    clCalc: ['计算（从上往下一行一行算，没有先乘除后加减）', 'Računanje (red po red odozgo nadole, bez prednosti množenja)', 'Calculation (line by line from the top; × ÷ do not go first)'],
    clSeq: ['逐行计算', 'Red po red', 'Line by line'], clMax: ['取最大的', 'Najveća', 'Highest of'], clMin: ['取最小的', 'Najmanja', 'Lowest of'], clAbs: ['取绝对值（去掉负号）', 'Apsolutna vrednost', 'Absolute value'],
    clWhen: ['只在满足条件时才算', 'Računaj samo kada je uslov ispunjen', 'Work it out only when a condition is met'], clElse: ['不满足时显示', 'Inače prikaži', 'Otherwise show'], clElseHint: ['空着 = 「—」', 'prazno = „—”', 'empty = “—”'],
    clSkipped: ['条件不满足，没有算', 'uslov nije ispunjen, ne računa se', 'the condition is not met, so it is not worked out'],
    clCond: ['条件', 'Uslovi', 'Conditions'], clAll: ['全部满足', 'Svi su ispunjeni', 'All are met'], clAny: ['任一满足', 'Bar jedan je ispunjen', 'Any is met'], clNot: ['取反', 'Obrnuto', 'Not'], clNotTip: ['满足变成不满足，不满足变成满足；没有数据还是无法判断', 'Ispunjeno postaje neispunjeno i obrnuto; bez podataka ostaje nepoznato', 'Met becomes not met and the other way round; no data stays unknown'],
    clPoint: ['测点', 'Tačka', 'Point'], clNumber: ['固定数', 'Broj', 'Number'], clGroup: ['一组（括号）', 'Grupa (zagrada)', 'Group (brackets)'], clSignal: ['开关 / 状态位', 'Signal / bit', 'Switch / status bit'], clCompare: ['比大小', 'Poređenje', 'Compare'], clCondGroup: ['一组条件', 'Grupa uslova', 'Group of conditions'],
    clAddRow: ['加一行', 'Dodaj red', 'Add line'], clUnknown: ['无法判断', 'nepoznato', 'unknown'], clMet: ['满足', 'ispunjeno', 'met'], clUnmet: ['不满足', 'nije ispunjeno', 'not met'], clBit: ['第几位', 'Bit', 'Bit'], clUp: ['上移', 'Gore', 'Move up'], clKindRow: ['这一行是什么', 'Vrsta reda', 'Kind of line'], clOp: ['运算', 'Operacija', 'Operation'],
    clNeedName: ['请填名称', 'Unesite naziv', 'Enter a name'], clDupName: ['已经有叫这个名字的计算测点了', 'Računska tačka sa tim nazivom već postoji', 'A calculated point with this name already exists'], clNameNote: ['填一种语言就行，没填的语言显示已填的。', 'Dovoljan je jedan jezik; za ostale se prikazuje popunjeni.', 'One language is enough; the others show what is filled in.'],
    clEditWarn: ['改了算法，用到它的画面、面板、曲线都跟着变（曲线的历史也按新算法显示），用到它的设备要重新现场核对。', 'Izmena načina računanja menja sve šeme, panele i trendove (i istoriju), a opremu koja je koristi treba ponovo proveriti na licu mesta.', 'Changing the calculation changes every screen, panel and trend using it, including past curves, and equipment using it must be checked on site again.'],
    clTooMany: ['最多用 16 个不同的测点', 'Najviše 16 različitih tačaka', 'At most 16 different points'],
    clOneSrc: ['只能用同一个来源的测点；历史曲线最多看最近 7 天。', 'Sve tačke moraju biti iz istog izvora; trend obuhvata najviše poslednjih 7 dana.', 'All points must come from one source; the trend covers at most the last 7 days.'],
    clBad: ['内容不对，请检查每一行', 'Neispravan sadržaj, proverite svaki red', 'Not valid, please check every line'], clMany: ['本厂已经有 100 个计算测点了，先删掉不用的', 'Već postoji 100 računskih tačaka; obrišite nepotrebne', 'There are already 100 calculated points; delete ones you no longer need'], clInUse: ['有画面在用，不能删除。先在画面里去掉它。', 'Koristi se na šemi i ne može se obrisati. Prvo je uklonite sa šeme.', 'A screen is using it, so it cannot be deleted. Remove it from the screen first.'], clOneSource: ['用到的测点要来自同一个来源', 'Sve tačke moraju biti iz istog izvora', 'All points must come from one source'], clBusy: ['正在算别的历史曲线，请稍后再试', 'Računaju se drugi trendovi, pokušajte malo kasnije', 'Other trends are being worked out, try again shortly'],
    clNoCsv: ['计算测点不能导出，只导出了真实测点', 'Računske tačke se ne izvoze; izvezene su samo stvarne', 'Calculated points cannot be exported; only real points were'], clNoShare: ['计算测点还不能放进推送的曲线组，先去掉再推送', 'Računske tačke se još ne mogu slati u grupi; prvo ih uklonite', 'Calculated points cannot be in a shared group yet; remove them first'],
  });
  const C = A.calc = {}, MAX = 12, MAX_POINTS = 16, OPS = [['+', '＋'], ['-', '－'], ['*', '×'], ['/', '÷']], CMP = [['>', '>'], ['>=', '≥'], ['<', '<'], ['<=', '≤'], ['=', '='], ['!=', '≠']], LANGS = [['zh', '中文'], ['sr', 'Srpski'], ['en', 'English']];
  const copy = x => JSON.parse(JSON.stringify(x)), sign = (list, k) => list.find(x => x[0] === k)?.[1] || k;
  const select = (list, value, fn, more = {}) => h('select', { ...more, onchange: e => fn(e.target.value) }, list.map(([k, text]) => h('option', { value: k, selected: k === value }, text)));
  const plain = v => v == null ? '—' : v.toLocaleString(A.locale(), { maximumSignificantDigits: 6 });
  const yes = v => t(v == null ? 'clUnknown' : v ? 'clYes' : 'clNo');

  // ---- 空白的行 ----
  const newOperand = k => k === 'number' ? { num: null } : k === 'group' ? { group: newCalc() } : { point: null };
  const newCalc = () => ({ mode: 'seq', abs: false, rows: [{ op: '+', x: { point: null } }] });
  const newTest = k => k === 'group' ? { not: false, group: newCond() } : k === 'compare' ? { not: false, op: '>', l: { point: null }, r: { num: null } } : { not: false, op: 'on', point: null, bit: null };
  const newCond = () => ({ mode: 'all', rows: [newTest('signal')] });
  const kindOf = x => 'group' in x ? 'group' : 'num' in x ? 'number' : 'point', testKind = r => 'group' in r ? 'group' : 'l' in r ? 'compare' : 'signal';

  // ---- 走一遍定义：用到的点、填完了没有 ----
  const inCalc = (c, f) => c.rows.forEach(r => inOperand(r.x, f)), inOperand = (x, f) => 'group' in x ? inCalc(x.group, f) : f(x);
  const inCond = (c, f) => c.rows.forEach(r => { if ('group' in r) inCond(r.group, f); else if ('l' in r) { inOperand(r.l, f); inOperand(r.r, f); } else f(r); });
  const walk = (d, f) => { if (d.calc) inCalc(d.calc, f); if (d.when) inCond(d.when, f); if (d.cond) inCond(d.cond, f); };
  const pointsOf = d => { const got = new Set(); walk(d, x => { if (x.point != null) got.add(x.point); }); return [...got]; };
  function full(d) {
    let ok = true; walk(d, x => { if ('num' in x ? x.num == null : x.point == null) ok = false; if ('bit' in x && x.point != null && (A.byId.get(x.point)?.kind !== 'bool') !== (x.bit != null)) ok = false; });
    return ok && pointsOf(d).length > 0;
  }

  // ---- 写成一句话，列表里看 ----
  const pn = id => A.byId.has(id) ? A.name(A.byId.get(id)) : '?';
  const sayX = x => 'group' in x ? `(${sayCalc(x.group)})` : 'num' in x ? plain(x.num) : pn(x.point);
  function sayCalc(c) {
    let s; if (c.mode !== 'seq') s = `${c.mode}(${c.rows.map(r => sayX(r.x)).join('; ')})`;
    else { let sum = false; s = ''; c.rows.forEach((r, i) => { if (!i) { s = sayX(r.x); return; } const mul = r.op === '*' || r.op === '/'; if (mul && sum) s = `(${s})`; sum = !mul; s += ` ${sign(OPS, r.op)} ${sayX(r.x)}`; }); } // 逐行算：加减之后再乘除要写出括号
    return c.abs ? `|${s}|` : s;
  }
  const sayTest = r => (r.not ? t('clNot') + ' ' : '') + ('group' in r ? `(${sayCond(r.group)})` : 'l' in r ? `${sayX(r.l)} ${sign(CMP, r.op)} ${sayX(r.r)}` : `${pn(r.point)}${r.bit != null ? ` [${r.bit}]` : ''} = ${t(r.op === 'on' ? 'clYes' : 'clNo')}`);
  const sayCond = c => c.rows.length === 1 ? sayTest(c.rows[0]) : `${t(c.mode === 'all' ? 'clAll' : 'clAny')}: ${c.rows.map(sayTest).join('; ')}`;
  const say = d => d.kind === 'bool' ? sayCond(d.cond) : sayCalc(d.calc) + (d.when ? `  ·  ${t('clWhen')}: ${sayCond(d.when)}` + (d.other != null ? `  ·  ${t('clElse')}: ${plain(d.other)}` : '') : '');

  // ---- 列表 ----
  C.open = async () => {
    await A.loadPoints(); const body = h('tbody'), edit = A.calcEdit, vals = new Map(); let d;
    let drawn = ''; const version = () => JSON.stringify([A.calcOn, A.calcs.map(c => [c.id, c.rev])]);
    const live = () => { if (version() !== drawn) { if (on) on.checked = A.calcOn; draw(); return; } /* 别人改了算法：怎么算和数值要一起换 */ for (const [id, e] of vals) { const n = A.now(id); e.textContent = n.fresh ? A.fmt(n.v, n.p) : '—'; } };
    function draw() {
      drawn = version(); vals.clear(); body.replaceChildren(...A.calcs.map(c => {
        const val = h('td', { class: 'num clVal' }); vals.set(c.id, val);
        return h('tr', {}, h('td', {}, A.name(c)), val, h('td', { class: 'clSay' }, say(c.def)), h('td', { class: 'nw' }, h('div', { class: 'row clActs' }, A.disp.get('tabs').includes('trend') && h('button', { type: 'button', onclick: () => { d.close(); A.go('trend', [c.id]); } }, t('trend')),
          edit && h('button', { type: 'button', onclick: () => editor(c, draw) }, t('editR')), edit && h('button', { type: 'button', class: 'danger', onclick: () => remove(c).then(draw).catch(A.fail) }, t('del')))));
      }), ...(A.calcs.length ? [] : [h('tr', {}, h('td', { colSpan: 4, class: 'muted' }, t('clNone')))])); live();
    }
    const on = edit && h('input', { type: 'checkbox', checked: A.calcOn, onchange: async () => {
      const want = on.checked; on.checked = A.calcOn; if (!want && !await A.ask(t('clOffAsk'), t('clTurnOff'), true)) return;
      try { await A.call('/calcs/enabled', { method: 'PUT', body: { enabled: want } }); await reload(); A.toast(t('saved')); } catch (e) { A.fail(e); } on.checked = A.calcOn; draw();
    } });
    const el = h('div', {}, h('p', { class: 'muted' }, t('clNote')), edit && h('div', { class: 'row clTop' }, h('button', { type: 'button', class: 'primary', onclick: () => editor(null, draw, 'number') }, t('clNewNum')), h('button', { type: 'button', class: 'primary', onclick: () => editor(null, draw, 'bool') }, t('clNewBool')), h('span', { class: 'grow' }), h('label', { class: 'check' }, on, t('clOn'))),
      h('div', { class: 'scroll clList' }, h('table', {}, h('thead', {}, h('tr', {}, [t('name'), t('clNow'), t('clHow'), ''].map((x, i) => h('th', { class: i === 1 ? 'num' : '' }, x)))), body)));
    d = A.dialog(t('clTitle'), el, [[t('close'), '', null]]); d.classList.add('clBox'); draw(); A.kb.rove(body, 'button');
    const timer = setInterval(live, 1000); d.addEventListener('close', () => clearInterval(timer));
  };
  /** 改完以后：点表、画面上的名称和数值马上跟上 */
  async function reload() { await A.loadPoints(); A.onPoints?.(); A.twin?.redraw(); }
  async function remove(c) { if (!await A.ask(t('clDelAsk', { x: A.name(c) }), t('del'), true)) return; try { await A.call(`/calcs/${c.id}?rev=${c.rev}`, { method: 'DELETE' }); } finally { await reload(); } A.toast(t('saved')); }

  // ---- 新建、修改 ----
  function editor(c, done, kind = c.kind) {
    const o = c ? { ...Object.fromEntries(LANGS.map(([k]) => ['name_' + k, c['name_' + k]])), unit: c.unit, decimals: c.decimals, def: copy(c.def) } : { name_zh: '', name_sr: '', name_en: '', unit: '', decimals: 2, def: kind === 'bool' ? { kind, cond: newCond() } : { kind, calc: newCalc(), when: null, other: null } };
    const def = o.def, start = JSON.stringify(o), box = h('div', { class: 'clEdit' }), result = h('b'), why = h('span', { class: 'muted' }), err = h('div', { class: 'err' }), bool = kind === 'bool';
    let cells = new Map(), seq = 0, soon = 0, busy = false, again = false, stop = false, typing = false, d;
    /** 每一行右边的「现在是多少」。宽度固定，数变了不跳 */
    const cell = (path, show) => { const e = h('span', { class: 'clNow' }, '—'); cells.set(path, s => { const [text, cls] = s ? show(s) : ['—', '']; e.textContent = text; e.className = 'clNow ' + (cls || ''); }); return e; };
    const verdict = s => s.v == null ? [t('clUnknown'), 'na'] : s.v ? ['✓ ' + t('clMet'), 'yes'] : ['✗ ' + t('clUnmet'), 'no'];
    function show(r) {
      const steps = r?.steps || {}; for (const [path, fn] of cells) fn(steps[path]);
      result.textContent = !r ? '—' : bool ? yes(r.value) : r.value == null ? '—' : A.fmt(r.value, { unit: o.unit.trim(), decimals: o.decimals }); why.textContent = r?.value == null && steps.when?.v === false ? t('clSkipped') : r?.why ? t('why_' + r.why) : '';
    }
    async function preview() {
      clearTimeout(soon); soon = 0; if (stop) return; const bad = !full(def) ? 'clUnfinished' : pointsOf(def).length > MAX_POINTS ? 'clTooMany' : ''; if (bad) { show(null); why.textContent = t(bad); return; }
      if (busy) { again = true; return; } busy = true; const my = seq; // 一次只问一个，网慢时不会互相作废
      try { const r = await A.call('/calcs/preview', { method: 'POST', body: { def } }); if (my === seq && box.isConnected) show(r); } catch (e) { if (e.status === 403) stop = true; if (my === seq && box.isConnected) { show(null); why.textContent = e.message; } } finally { busy = false; }
      if (again) { again = false; if (!soon) preview(); }
    }
    const changed = () => { seq++; clearTimeout(soon); show(null); why.textContent = t('clWait'); /* 旧算法的数不能留着 */ soon = setTimeout(preview, 300); };
    /** 结构变了就整片重画；滚动位置和焦点留着 */
    const redraw = focus => { const top = d ? d.scrollTop : 0; build(); if (d) d.scrollTop = top; if (focus) box.querySelector(`[data-f="${focus}"]`)?.focus(); changed(); };

    /** 同一个来源：除了正在选的这一格，别处已经定了来源就只列那个来源的 */
    const point = (x, path, numeric, more) => A.picker(x.point, id => { x.point = id; more?.(id); changed(); }, { label: t('clPoint'), only: p => { if (numeric && p.kind === 'bool') return false; let src = null; walk(def, y => { if (y !== x && y.point != null) src ??= A.byId.get(y.point)?.source; }); return !src || p.source === src; } });
    const number = (x, k, path) => A.number(x[k], v => { x[k] = v; changed(); }, { class: 'clNum', 'aria-label': t('clNumber'), 'data-f': path + '.num' });
    /** 一个量：测点、固定数，或一组（只能套一层）。返回 [选种类, 填内容, 组的内容] */
    function operand(x, set, path, group, sub) {
      const k = kindOf(x), kinds = [['point', t('clPoint')], ['number', t('clNumber')], ...(group ? [['group', t('clGroup')]] : [])];
      return [select(kinds, k, v => { set(newOperand(v)); redraw(path + '.kind'); }, { 'aria-label': t('clKindRow'), 'data-f': path + '.kind' }), k === 'point' ? point(x, path, true) : k === 'number' ? number(x, 'num', path) : h('span', { class: 'muted' }, sayCalcShort(x.group)), k === 'group' && calcBox(x.group, sub, false)];
    }
    const sayCalcShort = g => t({ seq: 'clSeq', max: 'clMax', min: 'clMin' }[g.mode]);
    const tools = (rows, i, path) => h('span', { class: 'clTools' }, h('button', { type: 'button', class: 'icon', disabled: i === 0, title: t('clUp'), 'aria-label': t('clUp'), 'data-f': `${path}.${i}.up`, onclick: () => { [rows[i - 1], rows[i]] = [rows[i], rows[i - 1]]; if (rows[0].x) rows[0].op = '+'; redraw(`${path}.${i - 1}.kind`); } }, '↑'),
      h('button', { type: 'button', class: 'icon', disabled: rows.length === 1, title: t('del'), 'aria-label': t('del'), onclick: () => { rows.splice(i, 1); if (rows[0].x) rows[0].op = '+'; redraw(path + '.add'); } }, '✕'));
    const adder = (rows, make, path) => h('button', { type: 'button', class: 'clAdd', disabled: rows.length >= MAX, 'data-f': path + '.add', onclick: () => { rows.push(make()); redraw(`${path}.${rows.length - 1}.kind`); } }, '＋ ' + t('clAddRow'));

    /** 一段计算：每行 运算 + 量，右边是算到这里的结果 */
    function calcBox(g, path, top) {
      const seqMode = g.mode === 'seq';
      return h('div', { class: top ? 'clPart' : 'clPart clSub' }, h('div', { class: 'row clHead' }, select([['seq', t('clSeq')], ['max', t('clMax')], ['min', t('clMin')]], g.mode, v => { g.mode = v; if (v !== 'seq') g.rows.forEach(r => { r.op = '+'; }); redraw(path + '.mode'); }, { 'aria-label': t('clOp'), 'data-f': path + '.mode' }), h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: g.abs, onchange: e => { g.abs = e.target.checked; changed(); } }), t('clAbs')), h('span', { class: 'grow' }), top && cell(path, s => ['= ' + plain(s.v), s.v == null ? 'na' : ''])), // 组的结果写在它那一行上
        g.rows.flatMap((r, i) => { const p = `${path}.${i}`, [kind, value, more] = operand(r.x, x => { r.x = x; }, p, top, p + '.g');
          return [h('div', { class: 'clRow' }, seqMode && i ? select(OPS, r.op, v => { r.op = v; changed(); }, { class: 'clOp', 'aria-label': t('clOp') }) : h('span', { class: 'clOp' }), kind, h('span', { class: 'clWhat' }, value), cell(p, s => [plain(s.v) + (seqMode && i ? `  → ${plain(s.run)}` : ''), s.v == null || (seqMode && s.run == null) ? 'na' : '']), tools(g.rows, i, path)), more]; }), adder(g.rows, () => ({ op: '+', x: { point: null } }), path));
    }
    /** 一组条件 */
    function condBox(g, path, top) {
      return h('div', { class: top ? 'clPart' : 'clPart clSub' }, h('div', { class: 'row clHead' }, select([['all', t('clAll')], ['any', t('clAny')]], g.mode, v => { g.mode = v; changed(); }, { 'aria-label': t('clCond'), 'data-f': path + '.mode' }), h('span', { class: 'grow' }), top && cell(path, verdict)),
        g.rows.flatMap((r, i) => { const p = `${path}.${i}`, k = testKind(r), kinds = [['signal', t('clSignal')], ['compare', t('clCompare')], ...(top ? [['group', t('clCondGroup')]] : [])];
          const not = h('label', { class: 'check clNot', title: t('clNotTip') }, h('input', { type: 'checkbox', checked: r.not, onchange: e => { r.not = e.target.checked; changed(); } }), t('clNot')), pick = select(kinds, k, v => { g.rows[i] = { ...newTest(v), not: r.not }; redraw(p + '.kind'); }, { 'aria-label': t('clKindRow'), 'data-f': p + '.kind' });
          let what, more = [];
          if (k === 'signal') {
            const word = r.point != null && A.byId.get(r.point)?.kind !== 'bool';
            what = [point(r, p, false, id => { const w = id != null && A.byId.get(id).kind !== 'bool'; if (!w) r.bit = null; if (w !== !!word) redraw(p + '.bit'); }), word && h('label', { class: 'clBit' }, t('clBit'), A.number(r.bit, v => { r.bit = v; changed(); }, { min: 0, max: 31, int: true, required: true, class: 'clNum', 'data-f': p + '.bit' })), select([['on', t('clYes')], ['off', t('clNo')]], r.op, v => { r.op = v; changed(); }, { 'aria-label': t('clSignal') })];
          } else if (k === 'compare') {
            const [lk, lv, lm] = operand(r.l, x => { r.l = x; }, p + '.l', top, p + '.l'), [rk, rv, rm] = operand(r.r, x => { r.r = x; }, p + '.r', top, p + '.r');
            what = [h('span', { class: 'clSide' }, lk, lv), select(CMP, r.op, v => { r.op = v; changed(); }, { class: 'clOp', 'aria-label': t('clCompare') }), h('span', { class: 'clSide' }, rk, rv)]; more = [lm, rm];
          } else { what = h('span', { class: 'muted' }, t(r.group.mode === 'all' ? 'clAll' : 'clAny')); more = [condBox(r.group, p + '.g', false)]; }
          const now = k === 'compare' ? s => { const [text, cls] = verdict(s); return [`${plain(s.l)} ${sign(CMP, r.op)} ${plain(s.r)}  ${text}`, cls]; } : verdict;
          return [h('div', { class: 'clRow clTest' }, not, pick, h('span', { class: 'clWhat' }, what), cell(p, now), tools(g.rows, i, path)), ...more]; }), adder(g.rows, () => newTest('signal'), path));
    }
    function build() {
      cells = new Map();
      box.replaceChildren(...(bool ? [h('h3', {}, t('clCond')), condBox(def.cond, 'cond', true)] : [h('h3', {}, t('clCalc')), calcBox(def.calc, 'calc', true),
        h('label', { class: 'check clWhen' }, h('input', { type: 'checkbox', checked: !!def.when, 'data-f': 'when', onchange: e => { def.when = e.target.checked ? newCond() : null; def.other = null; redraw('when'); } }), t('clWhen')),
        ...(def.when ? [condBox(def.when, 'when', true), h('label', { class: 'row clElse' }, t('clElse'), A.number(def.other, v => { def.other = v; changed(); }, { class: 'clNum' }), h('span', { class: 'muted' }, t('clElseHint')))] : [])]));
    }
    const order = [...LANGS].sort((a, b) => (b[0] === A.code()) - (a[0] === A.code()));
    const names = h('div', {}, h('div', { class: 'lbNames' }, order.map(([k, text]) => h('label', {}, h('small', {}, text), h('input', { value: o['name_' + k], maxLength: 80, lang: k, 'aria-label': `${t('name')} · ${text}`, oninput: e => { o['name_' + k] = e.target.value; } })))), h('p', { class: 'muted' }, t('clNameNote')));
    const look = !bool && h('div', { class: 'row clLook' }, h('label', { class: 'row' }, t('unit'), h('input', { class: 'clNum', value: o.unit, maxLength: 20, oninput: e => { o.unit = e.target.value; changed(); } })), h('label', { class: 'row' }, t('decimals'), A.number(o.decimals, v => { o.decimals = v; changed(); }, { min: 0, max: 6, int: true, required: true, class: 'clNum' })));
    const body = h('div', {}, names, look, h('p', { class: 'muted' }, t('clOneSrc')), c && h('p', { class: 'muted' }, t('clEditWarn')), box, h('div', { class: 'clResult' }, h('span', {}, t('clResult')), result, why), err);
    const dirty = () => typing || JSON.stringify(o) !== start;
    // 数字框离开时才认数：还在打的时候也算改过，旧数先清掉
    body.addEventListener('input', e => { if (e.target.inputMode !== 'decimal') return; typing = true; seq++; clearTimeout(soon); soon = 0; show(null); why.textContent = t('clUnfinished'); });
    body.addEventListener('focusout', e => { if (typing && e.target.inputMode === 'decimal' && e.target.validity.valid) { typing = false; changed(); } }); // 写得不对就还算没填完
    d = A.dialog(c ? A.name(c) : t(bool ? 'clNewBool' : 'clNewNum'), body, [[t('cancel'), '', () => !dirty() || A.ask(t('tpLeave'), t('ok'), true)], [t('save'), 'primary kb-ctrl', async () => {
      err.textContent = ''; if (!A.valid(body)) return false; const NM = LANGS.map(([k]) => 'name_' + k); for (const k of [...NM, 'unit']) o[k] = o[k].trim();
      if (!NM.some(k => o[k])) { err.textContent = t('clNeedName'); return false; } if (!full(def)) { err.textContent = t('clUnfinished'); return false; } if (pointsOf(def).length > MAX_POINTS) { err.textContent = t('clTooMany'); return false; }
      if (A.calcs.some(x => x.id !== c?.id && A.name(x) === A.name(o))) { err.textContent = t('clDupName'); return false; } // 选点时靠名称分
      try { await A.call('/calcs' + (c ? '/' + c.id : ''), { method: c ? 'PUT' : 'POST', body: { ...o, ...(c && { rev: c.rev }) } }); } catch (e) { err.textContent = e.message; return false; }
      await reload().catch(A.fail); done(); A.toast(t('saved'));
    }]]);
    d.classList.add('clBox'); d.addEventListener('cancel', e => { if (!dirty()) return; e.preventDefault(); A.ask(t('tpLeave'), t('ok'), true).then(x => { if (x) d.close(); }); });
    const was = A.isDirty, mine = A.isDirty = () => dirty() || !!was?.(); /* 切厂、关页面以前先问 */ const unload = e => { if (dirty()) e.preventDefault(); }; addEventListener('beforeunload', unload);
    build(); preview(); const timer = setInterval(() => { if (!soon && !busy && !typing && !document.hidden && !document.activeElement?.closest?.('.unitPop')) preview(); }, 2000); d.addEventListener('close', () => { stop = true; seq++; clearInterval(timer); clearTimeout(soon); removeEventListener('beforeunload', unload); if (A.isDirty === mine) A.isDirty = was; });
  }
})();
