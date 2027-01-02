'use strict';
/* ===== 智能分析：磨矿工艺分析。只看和录化验，不写回控制系统。 ===== */
(() => {
  const A = APP, { h, t } = A;
  Object.assign(TXT, {
    hlProcess: ['工艺分析', 'Analiza procesa', 'Process analysis'], pcNone: ['还没有磨矿回路。点「新建回路」，选磨机、给矿皮带和有的工艺测点。', 'Još nema kruga mlevenja. Kliknite „Novi krug” i izaberite mlin, traku i tačke.', 'No grinding circuit yet. Click “New circuit” and choose the mill, feed belt and points.'],
    pcNew: ['新建回路', 'Novi krug', 'New circuit'], pcName: ['回路名称', 'Naziv kruga', 'Circuit name'], pcCircuit: ['回路', 'Krug', 'Circuit'], pcMill: ['磨机（用它的运行信号）', 'Mlin (njegov signal rada)', 'Mill (its running signal)'], pcBelt: ['给矿皮带（处理量来源）', 'Traka za dovod (izvor kapaciteta)', 'Feed belt (throughput source)'], pcBeltAuto: ['自动：7 号皮带', 'Automatski: traka 7', 'Automatic: belt 7'], pcNoBelt: ['没找到皮带面板：先在画面里做带“7-8时”这种行的数据面板', 'Nema panela trake sa redovima po satima (npr. 7-8)', 'No belt data panel with hourly rows (e.g. 7-8) found'],
    pcGoal: ['优化目标', 'Cilj', 'Goal'], pcGoalRate: ['多处理矿量', 'Veći kapacitet', 'More throughput'], pcGoalEnergy: ['降低单位电耗', 'Manja potrošnja po toni', 'Lower energy per tonne'], pcP80Max: ['P80 不得超过（μm）', 'P80 najviše (μm)', 'P80 limit (μm)'], pcLag: ['取样比操作滞后（分钟）', 'Kašnjenje uzorka (min)', 'Sample lag (minutes)'], pcVars: ['工艺测点（有几项选几项；一项选多个点时相加）', 'Procesne tačke (koliko ima; više tačaka se sabira)', 'Process points (as available; several points are summed)'],
    pcScaleNote: ['倍率空着就和画面上显示的一样。', 'Prazan faktor = kao na šemi.', 'An empty scale = as on the screen.'], pcScale: ['倍率要核对：{x}', 'Proverite faktor: {x}', 'Check the scale: {x}'],
    v_power: ['磨机功率', 'Snaga mlina', 'Mill power'], v_speed: ['磨机转速', 'Brzina mlina', 'Mill speed'], v_water: ['给水量', 'Dovod vode', 'Water addition'], v_density: ['矿浆浓度', 'Gustina pulpe', 'Pulp density'], v_pressure: ['旋流器压力', 'Pritisak hidrociklona', 'Cyclone pressure'], v_level: ['泵池液位', 'Nivo pumpnog koša', 'Sump level'], v_ratio: ['水矿比', 'Odnos voda/ruda', 'Water to ore ratio'],
    v_rate: ['小时处理能力 t/h', 'Kapacitet t/h', 'Throughput t/h'], v_kwh_t: ['单位电耗 kWh/t', 'Potrošnja kWh/t', 'Energy kWh/t'], v_p80: ['P80 μm', 'P80 μm', 'P80 μm'],
    pcDays: ['最近 {x} 天', 'Poslednjih {x} dana', 'Last {x} days'], pcAdvice: ['工况对比和建议（只供工艺人员审核）', 'Poređenje i predlozi (samo za tehnologa)', 'Comparison and advice (for process engineers to review)'], pcCannot: ['暂不能给建议：', 'Predlog još nije moguć: ', 'No advice yet: '],
    pr_few_shifts: ['完整运行的班不足 20 个', 'manje od 20 punih smena', 'fewer than 20 full shifts'], pr_no_target: ['还没设 P80 上限', 'nije zadata granica P80', 'no P80 limit set'], pr_no_p80: ['相似工况里带 P80 化验、且够细的班不足 10 个，无法确认磨得一样细', 'nema dovoljno smena sa P80 u granici (bar 10), finoća se ne može potvrditi', 'fewer than 10 similar shifts with P80 within limit, fineness cannot be confirmed'], pr_few_similar: ['相似工况的班太少', 'premalo sličnih smena', 'too few similar shifts'],
    pcCurrent: ['最近 3 个班', 'Poslednje 3 smene', 'Last 3 shifts'], pcBest: ['相似工况较好的班', 'Bolje slične smene', 'Better similar shifts'], pcTry: ['可考虑逐步调整：{k} {a} → {b}', 'Razmotrite postepenu promenu: {k} {a} → {b}', 'Consider adjusting gradually: {k} {a} → {b}'], pcSame: ['和较好的班相比，可调的量没有明显差别', 'Nema bitne razlike u podesivim veličinama', 'No clear difference in adjustable values'],
    pcConf: ['可信度：{x}', 'Pouzdanost: {x}', 'Confidence: {x}'], c_low: ['低', 'niska', 'low'], c_medium: ['中', 'srednja', 'medium'], pcBasis: ['依据：{n} 个相似班里表现最好的四分之一（取中位数）；其中有 P80 的 {p} 个。限制：没有考虑设备状态变化和未记录的矿石性质；相关不等于因果，请小幅调整、看化验结果再定。', 'Osnova: medijana najbolje četvrtine od {n} sličnih smena; sa P80: {p}. Ograničenja: stanje opreme i nezabeležena svojstva rude nisu uzeti u obzir; menjajte postepeno i proverite analize.', 'Basis: median of the best quarter of {n} similar shifts; {p} with P80. Limits: equipment condition and unrecorded ore properties are not considered; change in small steps and check the lab results.'],
    pcShifts: ['按班统计', 'Po smenama', 'By shift'], sh_day: ['白班', 'Prva', 'Day'], sh_swing: ['中班', 'Druga', 'Afternoon'], sh_night: ['晚班', 'Noćna', 'Night'], pcDate: ['日期', 'Datum', 'Date'], pcShift: ['班次', 'Smena', 'Shift'], pcRunH: ['运行小时', 'Sati rada', 'Run hours'], pcTon: ['处理量 t', 'Količina t', 'Tonnes'], pcBalls: ['补球 kg', 'Kugle kg', 'Balls kg'], pcNoData: ['这段时间没有数据', 'Nema podataka za period', 'No data in this period'],
    pcLab: ['化验和补球记录', 'Analize i dodavanje kugli', 'Lab and ball records'], pcAdd: ['录一条', 'Dodaj zapis', 'Add record'], pcImport: ['导入 CSV', 'Uvezi CSV', 'Import CSV'], pcTemplate: ['列：取样时间, 结果时间, P80, F80, 浓度%, 矿石性质, 补球kg, 备注。时间写成 2027-01-01 08:30；有补球 kg 的行记为补球。', 'Kolone: vreme uzorka, vreme rezultata, P80, F80, gustina %, ruda, kugle kg, napomena. Vreme: 2027-01-01 08:30.', 'Columns: sampled at, result at, P80, F80, solids %, ore, balls kg, note. Time as 2027-01-01 08:30; a row with balls kg is a ball addition.'],
    pcSampled: ['取样时间', 'Vreme uzorka', 'Sampled at'], pcResult: ['结果时间', 'Vreme rezultata', 'Result at'], pcKind: ['类型', 'Vrsta', 'Type'], k_lab: ['化验', 'analiza', 'lab'], k_balls: ['补球', 'kugle', 'balls'], pcF80: ['F80 μm', 'F80 μm', 'F80 μm'], pcSolids: ['浓度 %', 'Gustina %', 'Solids %'], pcOre: ['矿石性质', 'Svojstvo rude', 'Ore type'], pcNote: ['备注', 'Napomena', 'Note'], pcSource: ['来源', 'Izvor', 'Source'], src_manual: ['录入', 'ručno', 'manual'], src_import: ['导入', 'uvoz', 'import'], pcImported: ['新增 {a} 条，重复 {s} 条', 'Dodato {a}, duplikata {s}', 'Added {a}, duplicates {s}'], pcBadFile: ['第 {x} 行看不懂', 'Red {x} nije razumljiv', 'Line {x} cannot be read'], pcDelAsk: ['删除 {x} 这条记录？', 'Obrisati zapis {x}?', 'Delete the record of {x}?'],
  });

  let M = null, current = null, days = 30;
  const num = (v, d = 1) => v == null ? '—' : v.toLocaleString(A.locale(), { maximumFractionDigits: d });
  const digits = k => k === 'ratio' ? 2 : k === 'rate' || k === 'p80' ? 0 : 1;
  const dt = s => new Date(s * 1000).toLocaleString(A.locale(), { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  const say = o => o ? (o[A.code()] || o.zh || o.en || o.sr || '') : '';
  const table = (head, rows) => h('div', { class: 'hlScroll' }, h('table', {}, h('thead', {}, h('tr', {}, head.map(x => h('th', {}, x)))), h('tbody', {}, rows)));
  const field = (label, el) => h('label', { class: 'hlField' }, h('span', {}, label), el);

  function settings(c, done) {
    const cfg = c?.config || {}, vars = {}; for (const v of M.vars) vars[v.key] = { points: [...cfg.vars?.[v.key]?.points || []], scale: cfg.vars?.[v.key]?.scale ?? 1, auto: cfg.vars?.[v.key]?.auto ?? true };
    const name = h('input', { maxLength: 100, value: c?.name || '' });
    const mill = h('select', {}, h('option', { value: '' }, '—'), M.mills.map(e => h('option', { value: e.id }, `${e.code} ${say(e.names)}`))); mill.value = c?.equipment_id || '';
    const belt = h('select', {}, h('option', { value: '' }, t('pcBeltAuto')), M.belts.map(b => h('option', { value: b.screen_id }, b.name))); belt.value = cfg.belt || '';
    const goal = h('select', {}, h('option', { value: 'rate' }, t('pcGoalRate')), h('option', { value: 'energy' }, t('pcGoalEnergy'))); goal.value = cfg.goal || 'rate';
    const p80 = h('input', { type: 'number', step: 'any', min: 0, value: cfg.p80_max ?? '' }), lag = h('input', { type: 'number', min: 0, max: 480, value: cfg.lag_min ?? 30 });
    const box = h('div');
    /* 倍率空着 = 每个点用画面上的倍率；存过的点倍率都一样时写出来是多少 */
    const follow = (k, v) => { const all = v.points.map(i => c?.scales?.[k]?.[i]), one = cfg.vars?.[k]?.auto && all[0] != null && all.every(x => x === all[0]); return t('hlFollow') + (one ? ` ×${all[0].toLocaleString(A.locale(), { maximumFractionDigits: 9 })}` : ''); };
    const draw = () => box.replaceChildren(...M.vars.map(v => { const got = vars[v.key];
      return h('div', { class: 'hlSlot' }, h('div', {}, t('v_' + v.key), h('small', {}, ` ${v.unit}`)),
        h('div', { class: 'chips' }, got.points.map(i => h('span', { class: 'chip' }, A.byId.has(i) ? A.pname(A.byId.get(i)) : '#' + i, h('button', { type: 'button', 'aria-label': t('unbind'), onclick: () => { got.points = got.points.filter(x => x !== i); draw(); } }, '×'))),
          h('button', { type: 'button', onclick: () => A.choose({ have: () => got.points, max: 12, add: ids => { got.points.push(...ids); draw(); } }) }, t('addPoint'))),
        h('div', { class: 'hlSlotOpts' }, got.points.length ? h('label', { class: 'check' }, t('hlScale'), h('input', { type: 'number', step: 'any', min: '0.000001', class: 'hlNum hlScale', value: got.auto ? '' : got.scale, placeholder: follow(v.key, got), title: t('hlFollowTip'), onchange: e => { const x = e.target; if (x.validity.badInput || x.value !== '' && !(+x.value > 0)) { A.toast(t('badNumber')); draw(); return; } got.auto = x.value === ''; got.scale = got.auto ? 1 : +x.value; } })) : null)); }));
    draw();
    A.dialog(c ? `${t('hlSet')} · ${c.name}` : t('pcNew'), h('div', {}, field(t('pcName'), name), field(t('pcMill'), mill), field(t('pcBelt'), belt), !M.belts.length && h('p', { class: 'hlWarn' }, t('pcNoBelt')), field(t('pcGoal'), goal), field(t('pcP80Max'), p80), field(t('pcLag'), lag), h('p', { class: 'muted' }, t('pcVars'), ' ', t('pcScaleNote')), box), [[t('cancel'), '', null], [t('save'), 'primary', async () => {
      if (!name.value.trim()) { A.toast(t('needName')); return false; }
      const got = await A.call('/process', { method: 'PUT', body: { id: c?.id ?? null, rev: c?.rev ?? 0, name: name.value.trim(), equipment_id: mill.value ? +mill.value : null, belt: belt.value ? +belt.value : null, goal: goal.value, p80_max: p80.value ? +p80.value : null, lag_min: +lag.value || 0, vars: Object.fromEntries(Object.entries(vars).filter(([, v]) => v.points.length)) } });
      current = got.id; A.toast(t('saved')); done();
    }]]).classList.add('wide');
  }

  function addSample(c, done) {
    const local = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
    const kind = h('select', {}, h('option', { value: 'lab' }, t('k_lab')), h('option', { value: 'balls' }, t('k_balls')));
    const at = h('input', { type: 'datetime-local', value: local() }), res = h('input', { type: 'datetime-local' });
    const nums = Object.fromEntries(['p80', 'f80', 'solids', 'balls_kg'].map(k => [k, h('input', { type: 'number', step: 'any', min: 0 })]));
    const ore = h('input', { maxLength: 100 }), note = h('input', { maxLength: 500 });
    const lab = h('div', {}, field(t('pcResult'), res), field(t('v_p80'), nums.p80), field(t('pcF80'), nums.f80), field(t('pcSolids'), nums.solids), field(t('pcOre'), ore)), balls = h('div', { hidden: true }, field(t('pcBalls'), nums.balls_kg));
    kind.onchange = () => { lab.hidden = kind.value !== 'lab'; balls.hidden = !lab.hidden; };
    A.dialog(t('pcAdd'), h('div', {}, field(t('pcKind'), kind), field(t('pcSampled'), at), lab, balls, field(t('pcNote'), note)), [[t('cancel'), '', null], [t('save'), 'primary', async () => {
      const sec = x => x.value ? Math.floor(new Date(x.value).getTime() / 1000) : null, isLab = kind.value === 'lab';
      await A.call(`/process/${c.id}/samples`, { method: 'POST', body: { items: [{ kind: kind.value, sampled_at: sec(at), result_at: isLab ? sec(res) : null, ...Object.fromEntries(Object.entries(nums).map(([k, x]) => [k, x.value && (k === 'balls_kg') !== isLab ? +x.value : null])), ore: isLab ? ore.value.trim() : '', note: note.value.trim() }] } });
      A.toast(t('saved')); done();
    }]]);
  }

  /** 引号里的逗号不分列；Excel 在塞语系统里常用分号 */
  function csv(text) {
    const lines = text.replace(/^\uFEFF/, '').split(/\r?\n/).filter(x => x.trim()), sep = (lines[0] || '').split(';').length > (lines[0] || '').split(',').length ? ';' : ',';
    return lines.map(line => { const out = ['']; let q = false; for (let i = 0; i < line.length; i++) { const c = line[i]; if (c === '"') { if (q && line[i + 1] === '"') { out[out.length - 1] += '"'; i++; } else q = !q; } else if (c === sep && !q) out.push(''); else out[out.length - 1] += c; } return out.map(x => x.trim()); });
  }
  function importCsv(c, done) {
    const file = h('input', { type: 'file', accept: '.csv,text/csv' });
    A.dialog(t('pcImport'), h('div', {}, h('p', { class: 'muted' }, t('pcTemplate')), file), [[t('cancel'), '', null], [t('ok'), 'primary', async () => {
      if (!file.files[0]) return false;
      const rows = csv(await file.files[0].text()).slice(1), items = [];
      for (const [n, r] of rows.entries()) {
        const time = s => { if (!s) return null; const m = /^(\d{4})[-./](\d{1,2})[-./](\d{1,2})[ T](\d{1,2}):(\d{2})/.exec(s); return m ? Math.floor(new Date(m[1], m[2] - 1, m[3], m[4], m[5]).getTime() / 1000) : NaN; };
        const value = s => s ? Number(s.replace(',', '.')) : null;
        const balls = value(r[6]), item = { kind: balls != null ? 'balls' : 'lab', sampled_at: time(r[0]), result_at: time(r[1]), p80: value(r[2]), f80: value(r[3]), solids: value(r[4]), ore: r[5] || '', balls_kg: balls, note: r[7] || '' };
        if (!item.sampled_at || Object.values(item).some(x => Number.isNaN(x))) { A.toast(t('pcBadFile', { x: n + 2 }), 6000); return false; }
        items.push(item);
      }
      if (!items.length) return false;
      const got = await A.call(`/process/${c.id}/samples`, { method: 'POST', slow: true, body: { items, source: 'import' } });
      A.toast(t('pcImported', { a: got.added, s: got.skipped }), 5000); done();
    }]]);
  }

  function advice(a) {
    const keys = ['rate', 'kwh_t', 'p80', 'ratio', 'speed', 'density', 'pressure', 'level'];
    return h('section', { class: 'card' }, h('h2', {}, t('pcAdvice')),
      a.reasons.length > 0 && h('p', { class: 'hlWarn' }, t('pcCannot') + a.reasons.map(r => t('pr_' + r)).join('; ')),
      a.changes.map(c => h('p', {}, h('b', {}, t('pcTry', { k: t('v_' + c.key), a: num(c.current, digits(c.key)), b: num(c.best, digits(c.key)) })))),
      !a.reasons.length && !a.changes.length && h('p', {}, t('pcSame')),
      a.best && table(['', t('pcCurrent'), t('pcBest')], keys.filter(k => a.current[k] != null || a.best[k] != null).map(k => h('tr', {}, h('td', {}, t('v_' + k)), h('td', { class: 'num' }, num(a.current[k], digits(k))), h('td', { class: 'num' }, num(a.best[k], digits(k)))))),
      a.best && h('p', { class: 'muted' }, t('pcBasis', { n: a.compared, p: a.with_p80 }), a.confidence ? ' ' + t('pcConf', { x: t('c_' + a.confidence) }) : ''));
  }
  function trend(key, shifts) {
    const cv = h('canvas', { class: 'hlChart', role: 'img', 'aria-label': t('v_' + key) }), at = { night: -4, day: 11, swing: 19 };
    const times = shifts.map(r => new Date(`${r.date}T00:00`).getTime() + at[r.shift] * 3600000), got = shifts.map(r => r[key]);
    const view = { start: times[0], end: times.at(-1) + 1, hover: null }, lane = { canvas: cv, series: { t: times, avg: got, min: [], max: [] }, fmt: v => num(v, digits(key)), empty: t('noData') };
    new ResizeObserver(() => CHART.draw(lane, view, A.locale())).observe(cv);
    return h('div', { class: 'hlCurve' }, h('b', {}, t('v_' + key)), cv);
  }

  A.processPage = async (box, here) => {
    const got = await A.call('/process'); if (!here()) return; M = got;
    if (!M.circuits.some(c => c.id === current)) current = M.circuits[0]?.id ?? null;
    const c = M.circuits.find(x => x.id === current), reload = () => A.processPage(box, here).catch(A.fail);
    const pick = h('select', { 'aria-label': t('pcCircuit'), onchange: () => { current = +pick.value; reload(); } }, M.circuits.map(x => h('option', { value: x.id }, x.name))); if (c) pick.value = c.id;
    const span = h('select', { 'aria-label': t('pcShifts'), onchange: () => { days = +span.value; reload(); } }, [7, 30, 90].map(n => h('option', { value: n }, t('pcDays', { x: n })))); span.value = days;
    const bar = h('div', { class: 'row gap' }, c && pick, c && span, c && M.can_edit && h('button', { onclick: () => settings(c, reload) }, t('hlSet')), M.can_edit && h('button', { onclick: () => settings(null, reload) }, t('pcNew')));
    if (!c) { box.replaceChildren(bar, h('div', { class: 'empty' }, t('pcNone'))); return; }
    box.replaceChildren(bar, h('div', { class: 'empty' }, t('loading')));
    const [d, samples] = await Promise.all([A.call(`/process/${c.id}/analysis?days=${days}`, { slow: true }), A.call(`/process/${c.id}/samples`)]); if (!here()) return;
    const head = [t('pcDate'), t('pcShift'), t('pcRunH'), t('pcTon'), t('v_rate'), t('v_kwh_t'), t('v_ratio'), t('v_p80'), t('pcBalls')];
    const filled = d.shifts.filter(r => r.ton != null || r.run_hours);
    const lab = h('section', {}, h('div', { class: 'row gap' }, h('h2', { class: 'grow' }, t('pcLab')), M.can_edit && h('button', { onclick: () => addSample(c, reload) }, t('pcAdd')), M.can_edit && h('button', { onclick: () => importCsv(c, reload) }, t('pcImport'))),
      samples.length ? table([t('pcSampled'), t('pcKind'), t('v_p80'), t('pcF80'), t('pcSolids'), t('pcOre'), t('pcBalls'), t('pcNote'), t('pcSource'), ''], samples.slice(0, 50).map(s => h('tr', {}, h('td', {}, dt(s.sampled_at)), h('td', {}, t('k_' + s.kind)), ['p80', 'f80', 'solids'].map(k => h('td', { class: 'num' }, num(s[k]))), h('td', {}, s.ore), h('td', { class: 'num' }, num(s.balls_kg, 0)), h('td', {}, s.note), h('td', {}, t('src_' + s.source)), h('td', {}, M.can_edit && h('button', { type: 'button', class: 'danger', onclick: async () => { if (!await A.ask(t('pcDelAsk', { x: dt(s.sampled_at) }), t('del'), true)) return; try { await A.call(`/process/${c.id}/samples/${s.id}`, { method: 'DELETE' }); reload(); } catch (e) { A.fail(e); } } }, t('del')))))) : h('p', { class: 'muted' }, t('hlNothing')));
    box.replaceChildren(...[bar, !d.belt && h('p', { class: 'hlWarn' }, t('pcNoBelt')), Object.keys(c.scale_issues).length > 0 && h('p', { class: 'hlWarn' }, t('pcScale', { x: Object.entries(c.scale_issues).map(([k, x]) => t('v_' + k) + ' – ' + t('q_' + x)).join('; ') })), advice(d.advice), filled.length > 0 && h('section', {}, trend('rate', filled), trend('kwh_t', filled)),
      h('section', {}, h('h2', {}, `${t('pcShifts')}${d.belt ? ' · ' + d.belt : ''}`), filled.length ? table(head, [...filled].reverse().map(r => h('tr', {}, h('td', {}, r.date), h('td', {}, t('sh_' + r.shift)), h('td', { class: 'num' }, r.run_hours), h('td', { class: 'num' }, num(r.ton, 0)), h('td', { class: 'num' }, num(r.rate, 0)), h('td', { class: 'num' }, num(r.kwh_t, 2)), h('td', { class: 'num' }, num(r.ratio, 2)), h('td', { class: 'num' }, num(r.p80, 0)), h('td', { class: 'num' }, num(r.balls_kg, 0))))) : h('p', { class: 'muted' }, t('pcNoData'))), lab].filter(Boolean));
  };
})();
Object.assign(TXT, { process_sample: ['化验记录不完整或时间不对', 'Zapis analize je nepotpun ili vreme nije ispravno', 'The lab record is incomplete or its time is wrong'] });
