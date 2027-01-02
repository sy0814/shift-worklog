'use strict';
/* ===== 变量在 PLC 里的连接、组、地址（A.plc）=====
   WinCC「变量管理」的表：A 列变量名，F 连接，G 组，H 地址。按变量名写到已有的点上，不新建。
   地址表是敏感资料：单独取、单独存在 A.plc.map 里，不放进 A.points，所以离线 HTML、画面文件、导出变量都不会带上。 */
Object.assign(TXT, {
  plc_conn: ['连接', 'Veza', 'Connection'], plc_group: ['组', 'Grupa', 'Group'], plc_address: ['地址', 'Adresa', 'Address'],
  plcTImport: ['导入连接和地址', 'Uvezi veze i adrese', 'Import connections and addresses'],
  plcTIntro: ['用 WinCC 变量管理的表：A 列变量名，F 列连接，G 列组，H 列地址。按变量名对上的才导入，空格子不改，别的列不看。', 'Tabela iz WinCC upravljanja promenljivama: kolona A naziv, F veza, G grupa, H adresa. Uvozi se samo ono što se poklopi po nazivu. Prazna polja se ne menjaju, ostale kolone se ne čitaju.', 'Use the WinCC tag management table: column A tag name, F connection, G group, H address. Only tags that match by name are imported. Empty cells change nothing and other columns are ignored.'],
  plcTChoose: ['选 Excel 或 CSV 文件', 'Izaberi Excel ili CSV fajl', 'Choose Excel or CSV file'], plcTPaste: ['也可以从 Excel 复制整行（从 A 列开始），粘贴到这里', 'Ili kopirajte cele redove iz Excela (od kolone A) i nalepite ovde', 'Or copy whole rows from Excel (starting at column A) and paste them here'],
  plcTSheet: ['工作表', 'List', 'Sheet'], plcTNow: ['现在', 'Sada', 'Now'], plcTNone: ['还没选文件，也没粘贴', 'Fajl nije izabran i ništa nije nalepljeno', 'No file chosen and nothing pasted'],
  plcTSum: ['要改 {a} 个，系统里没有 {c} 个，有问题 {d} 个，不用改 {e} 个。', 'Za izmenu: {a}, nema u sistemu: {c}, neispravno: {d}, bez izmene: {e}.', 'To change: {a}, not in the system: {c}, with problems: {d}, unchanged: {e}.'],
  plcTWidth: ['列数不对（CSV 里带逗号的地址要加引号）', 'Pogrešan broj kolona (adresu sa zarezom u CSV-u stavite pod navodnike)', 'Wrong number of columns (quote addresses that contain a comma in CSV)'], plcTLong: ['超过 1024 个字', 'Duže od 1024 znaka', 'Longer than 1024 characters'],
  plcTChars: ['里面有换行或乱码', 'Sadrži prelom reda ili nečitljive znakove', 'Contains a line break or unreadable characters'],
  plcTDone: ['已导入 {x} 个', 'Uvezeno: {x}', 'Imported {x}'], plcTCols: ['已导入 {x} 个。要在列表里看到，请在「显示设置 → 列表显示哪些列」勾上连接、组、地址。', 'Uvezeno: {x}. Da se vide u listi, u „Podešavanje prikaza → Kolone u listi” označite vezu, grupu i adresu.', 'Imported {x}. To see them in the list, tick Connection, Group and Address in “Display settings → List columns”.'],
  plcTStale: ['有人刚改过，已按最新的重新核对，请再看一遍', 'Neko je upravo izmenio podatke. Poređenje je osveženo, pregledajte ponovo.', 'Someone just changed the data. The comparison was refreshed, please check it again.'],
  plcTBadFile: ['这个文件读不了。请用 .xlsx（旧的 .xls 先另存为 .xlsx），不能有打开密码。', 'Fajl ne može da se pročita. Koristite .xlsx (stari .xls sačuvajte kao .xlsx), bez lozinke.', 'This file cannot be read. Use .xlsx (save an old .xls as .xlsx first) without a password.'], plcTBig: ['文件太大（最多 10 MB、20 张工作表）', 'Fajl je prevelik (najviše 10 MB i 20 listova)', 'The file is too large (10 MB and 20 sheets at most)'], plcTRows: ['行数太多（最多 10000 行）', 'Previše redova (najviše 10000)', 'Too many rows (10,000 at most)'], plcTBadField: ['连接、组、地址填得不对', 'Veza, grupa ili adresa nisu ispravni', 'The connection, group or address is not valid'],
});
(() => {
  const A = APP, { h, t } = A, KEYS = ['plc_conn', 'plc_group', 'plc_address'], STEP = 200, MAX = 5000, P = A.plc = { KEYS, map: new Map(), ready: false };
  /** 一个点的 [连接, 组, 地址]，没有就是空的 */
  P.of = id => { const r = P.map.get(id); return KEYS.map(k => r?.[k] || ''); };
  let turn = 0;
  /** 返回 true = 和手上的不一样了 */
  P.load = async () => { const my = ++turn, was = JSON.stringify([...P.map.values()]), got = await A.call('/points/plc'); if (A.denied || my !== turn) return false; P.map = new Map(got.map(r => [r.id, r])); P.ready = true; return JSON.stringify(got) !== was; };
  P.forget = () => { turn++; P.map = new Map(); P.ready = false; };

  // ---- 读表 ----
  const fold = s => s.toLowerCase().replace(/\[.*?\]|[\s_\-()（）]/g, '');
  const HEAD = { plc_conn: ['连接', 'connection', 'veza', 'verbindung'], plc_group: ['组', '变量组', 'group', 'taggroup', 'grupa', 'gruppe'], plc_address: ['地址', 'address', 'adresa', 'adresse'] };
  /** 有表头的照表头找列（前 20 行里认，A 列要是「名称」这类字），没有的按 F、G、H */
  P.headOf = rows => {
    for (let i = 0; i < Math.min(rows.length, 20); i++) { if (!A.vars.isName(rows[i][0] || '')) continue; const cells = rows[i].map(fold), cols = {}; for (const k of KEYS) { const n = cells.findIndex((c, j) => j && HEAD[k].includes(c)); if (n > 0) cols[k] = n; } if (cols.plc_address && Object.keys(cols).length > 1) return { at: i, cols, width: cells.length }; }
    return { at: -1, cols: { plc_conn: 5, plc_group: 6, plc_address: 7 }, width: 8 };
  };
  /** 文字 → 行。三种分隔符都试：认得表头的优先，再看各行够不够 8 列。从 Excel 粘贴的是制表符，地址里的逗号不会被拆开 */
  P.rowsOf = text => {
    text = text.replace(/^\ufeff/, ''); const score = rows => { const part = rows.slice(0, 50); return (P.headOf(rows).at >= 0 ? 1000 : 0) + (part.length ? 100 * part.reduce((n, r) => n + Math.min(r.length, 8) / 8, 0) / part.length : 0); };
    const got = ['\t', ';', ','].map(sep => ({ rows: A.vars.split(text, sep, true), loose: sep === '\t' })).filter(x => x.rows).sort((a, b) => score(b.rows) - score(a.rows)); return got[0] || { rows: null, loose: true };
  };
  P.match = (rows, src, loose) => {
    const { at, cols, width } = P.headOf(rows), need = Math.max(...Object.values(cols));
    return A.vars.pair(rows, at, null, src).map(({ r, from, p, dup }) => {
      const cells = [...r]; while (cells.length > width && !cells.at(-1).trim()) cells.pop();
      const val = KEYS.map(k => (cols[k] ? r[cols[k]] || '' : '').trim()), out = { tag: r[0], from, p, val, patch: {} };
      if (!p) return { ...out, state: 'none' };
      if (dup) return { ...out, state: 'dup' };
      if (!loose && cells.length > width || (r.length <= need && at < 0 && r.length < 6)) return { ...out, state: 'bad', bad: t('plcTWidth') };
      if (val.some(v => /[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffd]/u.test(v))) return { ...out, state: 'bad', bad: t('plcTChars') }; // 一格不对，服务器整批都不收
      if (val.some(v => v.length > 1024)) return { ...out, state: 'bad', bad: t('plcTLong') };
      const now = out.base = P.of(p.id); /* 预览时的旧值，提交时核对 */ KEYS.forEach((k, i) => { if (val[i] && val[i] !== now[i]) out.patch[k] = val[i]; });
      return { ...out, state: Object.keys(out.patch).length ? 'change' : 'same' };
    });
  };

  // ---- 导入窗口 ----
  const ORDER = ['bad', 'dup', 'change', 'none', 'same'], CLS = { bad: 'bad', dup: 'warn', change: 'good', none: '', same: '' };
  P.open = async done => {
    await P.load(); if (A.denied) return; // 先拿到最新的，才知道哪些要改
    let sheets = [], at = 0, loose = true, broken = false, src = A.meta.sources.length === 1 ? A.meta.sources[0].code : '', res = [], limit = STEP, asked = 0;
    const fname = h('span', { class: 'muted tagcode', role: 'status' }), sheet = h('select', { 'aria-label': t('plcTSheet'), title: t('plcTSheet'), disabled: true, onchange: e => { at = +e.target.value; limit = STEP; draw(); } });
    const take = (list, free) => { sheets = list; loose = free; at = Math.max(0, list.findIndex(s => s.rows.length)); limit = STEP; draw(); };
    const text = (s, name) => { const { rows, loose: free } = P.rowsOf(s); broken = !rows; take([{ name, rows: rows || [] }], free); };
    const file = h('input', { type: 'file', accept: '.xlsx,.csv,.txt', hidden: true, onchange: async () => {
      const f = file.files[0]; file.value = ''; if (!f) return; const my = ++asked; fname.textContent = t('loading'); paste.value = ''; take([], true); broken = false;
      try {
        if (/\.(csv|txt)$/i.test(f.name)) { const s = A.vars.decode(await f.arrayBuffer()).text; if (my === asked) text(s, f.name); }
        else { const body = new FormData(); body.append('file', f); const r = await A.call('/points/table', { method: 'POST', slow: true, body }); if (my === asked) take(r.sheets, true); }
        if (my === asked) fname.textContent = f.name;
      } catch (e) { if (my === asked) { fname.textContent = ''; A.fail(e); } }
    } });
    const paste = h('textarea', { rows: 2, class: 'plcPaste', placeholder: t('plcTPaste'), 'aria-label': t('plcTPaste'), oninput: () => { asked++; fname.textContent = ''; text(paste.value, ''); } });
    const body = h('tbody'), sum = h('span', { role: 'status' }), more = h('button', { onclick: () => { limit += STEP; draw(); } }, t('loadMore'));
    const box = h('div', {}, h('p', { class: 'muted' }, t('plcTIntro')), h('div', { class: 'row gap', style: 'margin-top:10px' }, file, h('button', { class: 'primary', onclick: () => file.click() }, t('plcTChoose')), sheet, A.meta.sources.length > 1 && h('select', { 'aria-label': t('vSrc'), onchange: e => { src = e.target.value; draw(); } }, [['', t('vSrc')], ...A.meta.sources.map(s => [s.code, `${s.code} · ${s.name}`])].map(([k, l]) => h('option', { value: k, selected: k === src }, l))), fname), paste,
      h('div', { class: 'scroll imTable varTable' }, h('table', {}, h('thead', {}, h('tr', {}, [t('tag'), t('comment'), ...KEYS.map(k => t(k)), t('state')].map(x => h('th', {}, x)))), body)), h('div', { class: 'imSum row' }, sum, more));
    const d = A.dialog(t('plcTImport'), box, [[t('cancel'), '', null], [t('vGo'), 'primary', async () => {
      const items = res.filter(r => r.state === 'change').map(r => ({ id: r.p.id, ...r.patch, base_plc: r.base })); if (!items.length) return false;
      if (items.length > MAX) { A.toast(t('vMax')); return false; }
      let r; try { r = await A.call('/points/import', { method: 'POST', slow: true, body: { items } }); } catch (e) { if (e.status !== 409) throw e; await Promise.all([A.loadPoints(), P.load()]); draw(); A.toast(t('plcTStale'), 6000); return false; }
      await P.load(); const seen = KEYS.every(k => A.disp.get('columns').includes(k)); A.toast(t(seen ? 'plcTDone' : 'plcTCols', { x: r.updated }), seen ? 4000 : 10000); done();
    }]]); d.classList.add('wide');
    const go = d.querySelector('.foot .primary');
    function draw() {
      const rows = sheets[at]?.rows || [], need = rows.length > 0 && !src;
      sheet.disabled = sheets.length < 2; sheet.replaceChildren(...(sheets.length ? sheets : [{ name: '' }]).map((s, i) => h('option', { value: String(i), selected: i === at }, s.name || t('plcTSheet'))));
      res = need ? [] : P.match(rows, src, loose).sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state));
      const n = Object.fromEntries(ORDER.map(k => [k, 0])); for (const r of res) n[r.state]++;
      body.replaceChildren(...res.slice(0, limit).map(r => { const now = r.base || []; return h('tr', { class: ['change', 'bad', 'dup'].includes(r.state) ? '' : 'off' }, h('td', { class: 'tagcode' }, `${r.from}:${r.tag}`), h('td', {}, r.p ? A.name(r.p) : '—'), KEYS.map((k, i) => h('td', { class: 'tagcode' }, r.val[i] || '—', r.patch[k] && now[i] && h('small', { class: 'muted' }, t('vWas', { x: now[i] })))), h('td', {}, h('span', { class: 'pill ' + CLS[r.state] }, t('v_' + r.state)), r.bad && h('small', {}, r.bad))); }));
      if (!res.length) body.append(h('tr', {}, h('td', { colSpan: 6, class: 'muted' }, t(broken ? 'vQuote' : need ? 'vNeedSrc' : sheets.length && (fname.textContent || paste.value.trim()) ? 'vEmpty' : 'plcTNone'))));
      more.hidden = res.length <= limit; sum.textContent = res.length ? t('plcTSum', { a: n.change, c: n.none, d: n.bad + n.dup, e: n.same }) + (res.length > limit ? ' ' + t('vMore', { x: limit }) : '') : '';
      go.textContent = n.change ? t('vGoN', { x: n.change }) : t('vGo'); go.disabled = !n.change;
    }
    draw();
  };
})();
