'use strict';
/* ===== 推送的曲线组、分析模板（/library） =====
   给谁看由服务器判断；这里只显示服务器给的、让有权限的人改。规则见 docs/WINCC_LIBRARY_DESIGN.md。 */
(() => {
  const A = APP, { h, t } = A;
  Object.assign(TXT, {
    lbMine: ['我的', 'Moje', 'Mine'], lbGot: ['推送的', 'Poslate grupe', 'Shared'], lbNew: ['新', 'novo', 'new'], lbPush: ['推送…', 'Pošalji…', 'Share…'], lbPushSet: ['推送设置…', 'Podešavanje slanja…', 'Sharing…'],
    lbPushTitle: ['推送曲线组', 'Slanje grupe krivih', 'Share trend group'], lbPushNote: ['把现在这几条曲线和时间长短推送给别人看。收到的人不能改原件，可以「存成新组」变成自己的再改；你更新原件，大家看到的跟着变。', 'Šalje trenutne krive i trajanje drugima. Primaoci ne mogu da menjaju original, ali mogu da sačuvaju svoju kopiju; kad izmenite original, menja se svima.', 'Shares the current curves and time span. Recipients cannot change the original but can save their own copy; when you update the original, everyone sees the change.'],
    lbDel: ['删除推送的曲线组「{x}」？收到的人就看不到了；他们自己另存的不受影响。', 'Obrisati poslatu grupu „{x}”? Primaoci je više neće videti; njihove kopije ostaju.', 'Delete the shared group “{x}”? Recipients will no longer see it; copies they saved stay.'],
    lbName: ['名称', 'Naziv', 'Name'], lbNameNote: ['填一种语言就行，没填的语言显示已填的。', 'Dovoljan je jedan jezik; za ostale se prikazuje popunjeni.', 'One language is enough; the others show what is filled in.'],
    auTitle: ['给谁看', 'Ko vidi', 'Who can see it'], auNone: ['只有我自己（不推送）', 'Samo ja (bez slanja)', 'Only me (not shared)'], auAll: ['所有人（能看监控的）', 'Svi (koji vide nadzor)', 'Everyone (who can view monitoring)'], auSome: ['指定的人', 'Izabrani', 'Selected people'],
    auOrg: ['按车间 / 单位', 'Po pogonu / jedinici', 'By workshop / unit'], auRole: ['按身份', 'Po ulozi', 'By role'], auUser: ['点名', 'Po imenu', 'By name'], auRule: ['车间和身份都选了：两样都符合的人才收到。点名的人另外加上。以后新来的人符合条件也会收到。', 'Ako su izabrani i pogon i uloga, dobijaju samo oni koji ispunjavaju oba. Imenovani se dodaju. Novi ljudi koji ispunjavaju uslov takođe dobijaju.', 'If both workshop and role are chosen, only people matching both receive it. Named people are added. New people who match will receive it too.'],
    auCount: ['你能看到的名单里，现在有 {x} 人会收到', 'Od ljudi koje vidite, sada prima: {x}', 'Of the people you can see, {x} will receive it now'], auGone: ['另有 {x} 个已失效，或不在你能看到的名单里', 'Još {x}: nevažeći ili ih ne vidite', '{x} more are no longer valid or not visible to you'], auClean: ['去掉它们', 'Ukloni ih', 'Remove them'], auEmpty: ['请至少选一个车间、身份或人', 'Izaberite bar jedan pogon, ulogu ili osobu', 'Choose at least one workshop, role or person'], auAnyOrg: ['全部车间', 'Svi pogoni', 'All workshops'], auAnyRole: ['全部身份', 'Sve uloge', 'All roles'], auPicked: ['已选 {x}', 'Izabrano: {x}', 'Selected: {x}'],
    hlTemplates: ['分析模板', 'Šabloni', 'Templates'], tpNote: ['模板写明一类设备看哪些量、怎么判断。在「设备健康」里给设备选模板。改了模板，已在用的设备不会自动变，要在设备页点「更新」。', 'Šablon određuje koje se veličine prate i kako se procenjuju. Šablon se bira u „Stanje opreme”. Izmena šablona ne menja opremu koja ga već koristi dok se tamo ne klikne „Ažuriraj”.', 'A template defines what is watched for a type of equipment and how it is judged. Choose it under “Equipment health”. Changing a template does not affect equipment already using it until “Update” is pressed there.'],
    tpNew: ['新建模板', 'Novi šablon', 'New template'], tpBuiltin: ['内置', 'ugrađen', 'built-in'], tpChanged: ['本厂改过', 'izmenjen', 'customized'], tpPushed: ['已推送', 'poslato', 'shared'], tpPrivate: ['只有我看得见', 'samo ja vidim', 'only I can see it'], tpGot: ['推送给我的', 'poslato meni', 'shared with me'], tpItems: ['{x} 项，判断 {y} 项', 'Stavki: {x}, procenjuje se: {y}', '{x} items, {y} judged'],
    tpEdit: ['编辑', 'Izmeni', 'Edit'], tpCopy: ['复制', 'Kopiraj', 'Copy'], tpReset: ['恢复默认', 'Vrati podrazumevano', 'Restore default'], tpResetAsk: ['把「{x}」恢复成系统自带的内容？本厂的改动会丢掉；已在用的设备不受影响。', 'Vratiti „{x}” na podrazumevano? Izmene se gube; oprema koja ga koristi ostaje ista.', 'Restore “{x}” to the built-in version? Your changes are lost; equipment already using it is not affected.'], tpDelAsk: ['删除模板「{x}」？已在用的设备照旧运行，只是以后不能再选它。', 'Obrisati šablon „{x}”? Oprema koja ga koristi radi dalje, ali se više ne može birati.', 'Delete the template “{x}”? Equipment already using it keeps working, but it can no longer be chosen.'],
    tpMill: ['球磨机有专门的判断规则，不能直接改。要自己调，先「复制」成自己的模板（改用通用判法）；每台磨机的限值在设备的「设置」里改。', 'Kuglični mlin ima posebna pravila i ne menja se direktno. Za izmene ga prvo kopirajte (opšti način procene); granice za svaki mlin su u njegovim podešavanjima.', 'The ball mill has dedicated rules and cannot be edited directly. Copy it to make your own (general judging); limits for each mill are in its settings.'], tpCopyOf: ['{x}（副本）', '{x} (kopija)', '{x} (copy)'], tpNone: ['还没有模板', 'Još nema šablona', 'No templates yet'],
    tpMeasured: ['测量项', 'Merene veličine', 'Measured items'], tpDerived: ['温差、极差', 'Razlike', 'Differences'], tpAddItem: ['加一项', 'Dodaj stavku', 'Add item'], tpAddDiff: ['加一个差值', 'Dodaj razliku', 'Add difference'], tpGroup: ['归到', 'Grupa', 'Group'], tpKind: ['类型', 'Vrsta', 'Type'], k_num: ['数值', 'broj', 'number'], k_temp: ['温度', 'temperatura', 'temperature'], k_vib: ['振动', 'vibracije', 'vibration'], k_bool: ['状态（只显示）', 'stanje (samo prikaz)', 'state (display only)'],
    tpUnit: ['单位', 'Jedinica', 'Unit'], tpRange: ['合理范围', 'Mogući opseg', 'Plausible range'], tpRangeNote: ['超出的读数当坏数据，不参与判断', 'vrednosti van opsega se ne koriste', 'readings outside are ignored'], tpMulti: ['可以连多个点，取', 'Više tačaka, uzima se', 'Several points, use the'], pk_max: ['最大的', 'najveća', 'highest'], pk_min: ['最小的', 'najmanja', 'lowest'],
    tpJudge: ['怎么判断', 'Procena', 'Judging'], j_: ['只显示，不判断', 'samo prikaz', 'display only'], j_rise: ['高出平时', 'više od uobičajenog', 'above usual'], j_fall: ['低于平时', 'niže od uobičajenog', 'below usual'], j_shift: ['偏离平时（高或低）', 'odstupa (više ili niže)', 'differs (either way)'], j_up_pct: ['高出平时 %', 'više od uobičajenog %', 'above usual by %'], j_down_pct: ['低于平时 %', 'niže od uobičajenog %', 'below usual by %'], j_shift_pct: ['偏离平时 %（高或低）', 'odstupa % (više ili niže)', 'differs by % (either way)'],
    tpLimit: ['超过多少算异常', 'Granica odstupanja', 'Limit'], tpMin: ['并且至少差', 'i najmanje za', 'and at least by'], tpTol: ['作为工况，±% 以内算相近', 'Radni uslov, slično u ±%', 'Operating condition, similar within ±%'], tpTolNote: ['负荷、转速这类决定其他量高低的填这个（最多 4 项）；不是就空着。', 'Popunite za opterećenje, brzinu i slično (najviše 4); inače ostavite prazno.', 'Fill in for load, speed and the like (up to 4); otherwise leave empty.'], tpWords: ['自动匹配的关键词', 'Reči za povezivanje', 'Matching words'], tpWordsNote: ['一行一条。一条里空格隔开的词都要有，前面加 - 的不能有。例如：轴承 温度 -电机', 'Jedan uslov po redu. Sve reči moraju da postoje, a one sa - ne smeju. Npr. ležaj temp -motor', 'One per line. All words must be present; words starting with - must not. E.g. bearing temp -motor'],
    tpOp: ['算法', 'Način', 'Method'], op_diff: ['第一项 − 第二项', 'prva − druga', 'first − second'], op_spread: ['同一项各点的最大 − 最小', 'najveća − najmanja tačka iste stavke', 'highest − lowest point of one item'], tpOf: ['用哪项', 'Stavke', 'Items'], tpNoName: ['（没写名称）', '(bez naziva)', '(no name)'],
    tpLeave: ['有没保存的修改，放弃吗？', 'Ima nesačuvanih izmena. Odbaciti?', 'There are unsaved changes. Discard them?'], auSearch: ['搜姓名', 'Traži ime', 'Search names'], tpUpdate: ['更新到新版', 'Ažuriraj šablon', 'Update template'],
    tpNeedName: ['请填名称', 'Unesite naziv', 'Enter a name'], tpNeedItem: ['至少要有一项', 'Potrebna je bar jedna stavka', 'At least one item is needed'], tpBadRange: ['「{x}」的合理范围：前一个要小于后一个', '„{x}”: početak opsega mora biti manji od kraja', '“{x}”: the range start must be below the end'], tpNeedLimit: ['「{x}」选了判断，要填超过多少算异常', '„{x}”: unesite granicu odstupanja', '“{x}”: enter the limit'], tpNeedOf: ['「{x}」没选好用哪项', '„{x}”: izaberite stavke', '“{x}”: choose the items'], tpManyTol: ['工况最多 4 项', 'Najviše 4 radna uslova', 'At most 4 operating conditions'], tpUsed: ['差值「{x}」在用它，先删那一个', 'Koristi je razlika „{x}”; prvo obrišite nju', 'The difference “{x}” uses it; delete that first'],
    g2_motor: ['电机', 'Motor', 'Motor'], g2_bearing: ['轴承和振动', 'Ležajevi i vibracije', 'Bearings and vibration'], g_drive: ['减速机 / 传动', 'Reduktor / pogon', 'Gearbox / drive'], g_hyd: ['液压', 'Hidraulika', 'Hydraulics'], g_process: ['工艺', 'Proces', 'Process'],
    lib_bad: ['内容不对，请检查', 'Neispravan sadržaj', 'The content is not valid'], lib_many: ['本厂已经有 100 个了，先删掉不用的', 'Već postoji 100 stavki; obrišite nepotrebne', 'There are already 100; delete ones you no longer need'], lib_busy: ['有人正在回测，稍后再试', 'Provera je u toku, pokušajte kasnije', 'A backtest is running, try again later'],
  });
  const L = A.lib = {}, LANGS = [['zh', '中文'], ['sr', 'Srpski'], ['en', 'English']], GROUPS = ['motor', 'drive', 'bearing', 'lub', 'cool', 'hyd', 'process', 'work'], JUDGES = ['', 'rise', 'fall', 'shift', 'up_pct', 'down_pct', 'shift_pct'];
  const say = L.say = o => o ? o[A.code()] || o.zh || o.en || o.sr || '' : '';
  const copy = x => JSON.parse(JSON.stringify(x));
  /** 分组名。球磨机沿用「主电机、主轴承」，通用模板不带「主」 */
  L.group = (g, mill) => t(!mill && ['motor', 'bearing'].includes(g) ? 'g2_' + g : 'g_' + g);
  L.list = kind => A.call('/library?kind=' + kind);
  const opts = (list, value) => list.map(([v, text]) => h('option', { value: v, selected: String(v) === String(value ?? '') }, text));

  /** 三种语言的名称；当前语言排第一 */
  function nameBox(names, onchange) {
    const order = [...LANGS].sort((a, b) => (b[0] === A.code()) - (a[0] === A.code()));
    return h('div', { class: 'lbNames' }, order.map(([k, text]) => h('label', {}, h('small', {}, text), h('input', { value: names[k] || '', maxLength: 60, lang: k, oninput: e => { names[k] = e.target.value.trim(); onchange?.(); } }))));
  }
  const clean = n => Object.fromEntries(LANGS.map(([k]) => [k, n[k] || '']));

  // ---- 给谁看 ----
  const EMPTY = () => ({ all: false, workshops: [], departments: [], roles: [], users: [] });
  /** 返回 { el, get() }；get() 没选全会抛错。people 是 /library/people 的结果 */
  function audience(value, people) {
    let mode = !value ? 'none' : value.all ? 'all' : 'some'; const a = { ...EMPTY(), ...copy(value || {}) };
    const KEYS = ['workshops', 'departments', 'roles', 'users'], known = Object.fromEntries(KEYS.map(k => [k, new Set(people[k].map(x => x.id))]));
    const depOf = new Map(people.departments.map(d => [d.id, d])), count = h('b'), gone = h('span', { class: 'row lbGone' });
    const flip = (k, id, on) => { a[k] = a[k].filter(x => x !== id); if (on) a[k].push(id); mark(); };
    const check = (k, id, text, cls) => h('label', { class: 'check ' + (cls || '') }, h('input', { type: 'checkbox', checked: a[k].includes(id), onchange: e => flip(k, id, e.target.checked) }), text);
    /** 和服务器同一条规则，只用来预先看大概多少人 */
    const gets = u => a.users.includes(u.id) || ((a.workshops.length + a.departments.length + a.roles.length > 0)
      && (!(a.workshops.length + a.departments.length) || a.departments.includes(u.department_id) || a.workshops.includes(u.workshop_id ?? depOf.get(u.department_id)?.workshop_id))
      && (!a.roles.length || a.roles.includes(u.role_id)));
    function mark() {
      box.disabled = mode !== 'some';
      count.textContent = mode === 'some' ? t('auCount', { x: people.users.filter(gets).length }) : '';
      const n = KEYS.reduce((s, k) => s + a[k].filter(i => !known[k].has(i)).length, 0);
      gone.replaceChildren(...n && mode === 'some' ? [h('span', { class: 'pill warnP' }, t('auGone', { x: n })), h('button', { type: 'button', onclick: () => { for (const k of KEYS) a[k] = a[k].filter(i => known[k].has(i)); mark(); } }, t('auClean'))] : []);
      picked.textContent = t('auPicked', { x: a.users.length });
    }
    const loose = people.departments.filter(d => !people.workshops.some(w => w.id === d.workshop_id));
    const org = people.workshops.length + people.departments.length > 1;
    const orgList = h('div', { class: 'lbList' }, [...people.workshops.flatMap(w => [check('workshops', w.id, h('b', {}, say(w.names))), ...people.departments.filter(d => d.workshop_id === w.id).map(d => check('departments', d.id, say(d.names), 'sub'))]), ...loose.map(d => check('departments', d.id, say(d.names)))]);
    const roleName = r => say(r.names) + (r.department_id && depOf.has(r.department_id) ? ` · ${say(depOf.get(r.department_id).names)}` : '');
    const roleList = h('div', { class: 'lbList' }, people.roles.map(r => check('roles', r.id, roleName(r))));
    // 点名：先按车间、身份筛，再搜名字
    const q = h('input', { type: 'search', placeholder: t('auSearch'), 'aria-label': t('auSearch'), oninput: () => users() }), picked = h('span', { class: 'muted' });
    const byOrg = h('select', { 'aria-label': t('auOrg'), onchange: () => users() }, h('option', { value: '' }, t('auAnyOrg')), people.workshops.map(w => h('option', { value: 'w' + w.id }, say(w.names))), people.departments.map(d => h('option', { value: 'd' + d.id }, say(d.names))));
    const byRole = h('select', { 'aria-label': t('auRole'), onchange: () => users() }, h('option', { value: '' }, t('auAnyRole')), people.roles.map(r => h('option', { value: r.id }, roleName(r))));
    const userList = h('div', { class: 'lbList tall' });
    function users() {
      const s = q.value.trim().toLowerCase(), o = byOrg.value, id = +o.slice(1);
      const found = people.users.filter(u => (!s || u.name.toLowerCase().includes(s)) && (!o || (o[0] === 'd' ? u.department_id === id : (u.workshop_id ?? depOf.get(u.department_id)?.workshop_id) === id)) && (!byRole.value || u.role_id === +byRole.value));
      userList.replaceChildren(...found.map(u => check('users', u.id, [u.name, h('small', { class: 'muted' }, [say(depOf.get(u.department_id)?.names), say(people.roles.find(r => r.id === u.role_id)?.names)].filter(Boolean).join(' · '))])), ...(found.length ? [] : [h('span', { class: 'muted' }, t('hlNothing'))]));
    }
    const part = (title, ...kids) => h('div', { class: 'lbPart' }, h('h3', {}, title), kids);
    const box = h('fieldset', { class: 'lbWho' }, h('p', { class: 'muted' }, t('auRule')), h('div', { class: 'lbCols' }, org && part(t('auOrg'), orgList), part(t('auRole'), roleList), part(t('auUser'), h('div', { class: 'row' }, q, org && byOrg, byRole, picked), userList)));
    const name = 'au' + Math.random().toString(36).slice(2);
    const radios = h('div', { class: 'row', role: 'radiogroup', 'aria-label': t('auTitle') }, [['none', 'auNone'], ['all', 'auAll'], ['some', 'auSome']].map(([m, k]) => h('label', { class: 'check' }, h('input', { type: 'radio', name, checked: mode === m, onchange: () => { mode = m; mark(); } }), t(k))));
    users(); mark();
    return { el: h('section', {}, h('h3', {}, t('auTitle')), radios, h('div', { class: 'row lbCount' }, count, gone), box), get: () => {
      if (mode === 'none') return null; if (mode === 'all') return { ...EMPTY(), all: true };
      if (!KEYS.some(k => a[k].length)) throw Error(t('auEmpty')); return { ...a, all: false };
    } };
  }

  /** 名称 + 给谁看。item = 已有的（改），没有就按 draft {names, data} 新建 */
  L.share = async (kind, item, draft, done) => {
    const people = await A.call('/library/people', { slow: true }), names = { ...(item || draft).names }, who = audience(item ? item.audience : { ...EMPTY(), all: false }, people), err = h('div', { class: 'err' });
    const body = h('div', { class: 'lbShare' }, h('p', { class: 'muted' }, t(kind === 'trend' ? 'lbPushNote' : 'tpNote')), item?.builtin ? null : [h('h3', {}, t('lbName')), nameBox(names), h('p', { class: 'muted' }, t('lbNameNote'))], who.el, err);
    A.dialog(t(kind === 'trend' ? 'lbPushTitle' : 'lbPushSet').replace('…', '') + (item ? ` · ${say(item.names)}` : ''), body, [[t('cancel'), '', null], [t('save'), 'primary kb-ctrl', async () => {
      err.textContent = '';
      try {
        if (!LANGS.some(([k]) => names[k])) throw Error(t('tpNeedName')); const to = who.get();
        const r = item ? await A.call('/library/' + item.id, { method: 'PUT', body: { rev: item.rev, names: clean(names), audience: to } }) : await A.call('/library', { method: 'POST', body: { kind, names: clean(names), data: draft.data, audience: to } });
        A.toast(t('saved')); Promise.resolve(done(r)).catch(A.fail); // 已经存好了：刷新失败也不留在这里，免得再按一次又建一个
      } catch (e) { err.textContent = e.message; return false; }
    }]]).classList.add('wide');
  };

  // ---- 没看过的推送：记在这台电脑上，只为显示「新」 ----
  const SEEN = 'winccLibSeen'; let seen = {}; try { seen = JSON.parse(localStorage.getItem(SEEN)) || {}; } catch { /* 当没看过 */ }
  L.fresh = x => x.pushed && !x.mine && seen[x.ref] !== x.content_rev;
  L.look = x => { if (!L.fresh(x)) return; seen[x.ref] = x.content_rev; try { localStorage.setItem(SEEN, JSON.stringify(seen)); } catch { /* 不让存就算了 */ } };

  // ---- 模板编辑 ----
  const blank = key => ({ key, names: { zh: '', sr: '', en: '' }, group: 'process', kind: 'num', unit: '', low: 0, high: 1000, words: [], multi: false, pick: 'max', judge: null, limit: null, min_delta: null, tol: null });
  const pct = j => !!j && j.endsWith('_pct');
  const limitUnit = (j, unit) => pct(j) ? '%' : unit;
  L.judgeText = m => m.judge ? `${t('j_' + m.judge).replace(/ ?%/, '')} ${m.limit ?? '?'}${limitUnit(m.judge, m.unit) ? ' ' + limitUnit(m.judge, m.unit) : ''}` : t('j_');
  /** item = 要改的；没有就按 draft 新建。readonly 只看 */
  L.edit = (item, draft, done) => {
    const off = !!item && !item.can_edit, data = copy((item || draft).data), names = { ...(item || draft).names }, err = h('div', { class: 'err' }), itemBox = h('div'), diffBox = h('div'), made = new Map();
    const title = x => say(x.names) || t('tpNoName');
    /** 随机编号：删掉的编号不能再给别的量用，设备上还绑着它的点 */
    const fresh = () => 'x' + Array.from(crypto.getRandomValues(new Uint8Array(9)), b => (b % 36).toString(36)).join('');
    const sources = () => data.diffs.forEach(x => x.refill?.()); // 测量项变了，差值能选的也跟着变
    const field = (text, ...kids) => h('div', { class: 'tpField' }, h('span', {}, t(text)), h('div', { class: 'row' }, kids.flat(2)));
    const num = (o, k, more) => A.number(o[k], v => { o[k] = v; o.touch?.(); }, { class: 'hlNum', disabled: off, ...more });
    const judge = (o, redraw) => [field('tpJudge', h('select', { 'aria-label': t('tpJudge'), onchange: e => { o.judge = e.target.value || null; if (!o.judge) o.limit = o.min_delta = null; else if (!pct(o.judge)) o.min_delta = null; redraw(true); } }, opts(JUDGES.map(j => [j, t('j_' + j)]), o.judge))),
      o.judge && field('tpLimit', num(o, 'limit', { min: 0.000001, max: 1e9, 'aria-label': t('tpLimit') }), limitUnit(o.judge, o.unit), pct(o.judge) && [h('span', {}, t('tpMin')), num(o, 'min_delta', { min: 0, max: 1e9, 'aria-label': t('tpMin') }), o.unit])];
    function card(o, list, fill, drop) {
      const head = h('span', { class: 'grow' }), sum = h('span', { class: 'muted' }), body = h('div', { class: 'tpForm' }), el = h('details', { class: 'tpItem' }, h('summary', {}, h('span', { class: 'tpSum' }, head, sum)), body);
      const mark = () => { head.textContent = title(o) + (o.unit ? ` (${o.unit})` : ''); sum.textContent = [L.group(o.group), o.kind === 'bool' ? t('k_bool') : o.tol ? `±${o.tol}%` : '', o.judge || (o.kind !== 'bool' && !o.tol) ? L.judgeText(o) : ''].filter(Boolean).join(' · '); };
      Object.defineProperty(o, 'touch', { value: mark, configurable: true }); // 不进 JSON
      const draw = keep => { const at = keep && [...body.querySelectorAll('select')].indexOf(document.activeElement); body.replaceChildren(...[field('lbName', nameBox(o.names, () => { mark(); if (o.kind) sources(); })), ...fill(draw), !off && h('div', { class: 'row' }, h('span', { class: 'grow' }), h('button', { type: 'button', class: 'danger', onclick: () => { const why = drop?.(); if (why) { A.toast(why, 4000); return; } list.splice(list.indexOf(o), 1); made.delete(o); if (o.kind) sources(); A.kb.after(el.parentNode, () => el.remove(), add); } }, t('del')))].flat().filter(Boolean)); if (at >= 0 && keep) body.querySelectorAll('select')[at]?.focus(); mark(); };
      made.set(o, { el, mark, draw }); draw(); return el;
    }
    const itemCard = o => card(o, data.items, redraw => [
      field('tpKind', h('select', { 'aria-label': t('tpKind'), onchange: e => { const was = o.kind; o.kind = e.target.value; if (o.kind === 'bool') Object.assign(o, { group: 'state', unit: '', low: 0, high: 1, judge: null, limit: null, min_delta: null, tol: null, pick: 'max' }); else { if (was === 'bool') Object.assign(o, { group: 'process', high: 1000 }); if (o.kind === 'temp') Object.assign(o, { unit: '℃', low: -40, high: 200 }); if (o.kind === 'vib') Object.assign(o, { unit: 'mm/s', low: 0, high: 100 }); } redraw(true); sources(); } }, opts(['num', 'temp', 'vib', 'bool'].map(k => [k, t('k_' + k)]), o.kind)),
        o.kind !== 'bool' && [h('span', {}, t('tpGroup')), h('select', { 'aria-label': t('tpGroup'), onchange: e => { o.group = e.target.value; o.touch(); } }, opts(GROUPS.map(g => [g, L.group(g)]), o.group))]),
      o.kind !== 'bool' && field('tpUnit', h('input', { value: o.unit, maxLength: 12, class: 'hlNum', 'aria-label': t('tpUnit'), onchange: e => { o.unit = e.target.value.trim(); redraw(); } })),
      o.kind !== 'bool' && field('tpRange', num(o, 'low', { required: true, 'aria-label': t('tpRange') }), '–', num(o, 'high', { required: true, 'aria-label': t('tpRange') }), h('small', { class: 'muted' }, t('tpRangeNote'))),
      field('tpMulti', h('input', { type: 'checkbox', checked: o.multi, 'aria-label': t('tpMulti'), onchange: e => { o.multi = e.target.checked; sources(); } }), o.kind !== 'bool' && h('select', { 'aria-label': t('tpMulti'), onchange: e => { o.pick = e.target.value; } }, opts([['max', t('pk_max')], ['min', t('pk_min')]], o.pick))),
      ...(o.kind === 'bool' ? [] : [...judge(o, redraw), field('tpTol', num(o, 'tol', { min: 1, max: 50, 'aria-label': t('tpTol') }), '%', h('small', { class: 'muted' }, t('tpTolNote')))]),
      field('tpWords', h('textarea', { rows: 2, 'aria-label': t('tpWords'), value: o.words.join('\n'), onchange: e => { o.words = e.target.value.split('\n').map(x => x.trim().slice(0, 40)).filter(Boolean).slice(0, 8); e.target.value = o.words.join('\n'); } }), h('small', { class: 'muted' }, t('tpWordsNote'))),
    ], () => { const d = data.diffs.find(x => x.of.includes(o.key)); return d && t('tpUsed', { x: title(d) }); });
    const diffCard = o => card(o, data.diffs, redraw => {
      const choices = i => [h('option', { value: '' }, '—'), ...opts(data.items.filter(x => x.kind !== 'bool' && (o.op === 'diff' || x.multi)).map(x => [x.key, title(x)]), o.of[i])], picks = [], pick = i => picks[i] = h('select', { 'aria-label': t('tpOf'), onchange: e => { o.of[i] = e.target.value; const src = data.items.find(x => x.key === e.target.value); if (src) { o.unit = src.unit; o.group = src.group === 'work' ? o.group : src.group; } redraw(true); } }, choices(i));
      Object.defineProperty(o, 'refill', { value: () => picks.forEach((s, i) => s.replaceChildren(...choices(i))), configurable: true }); // 只换下拉里的选项，别的框正填着的不动
      return [field('tpOp', h('select', { 'aria-label': t('tpOp'), onchange: e => { o.op = e.target.value; o.of = o.op === 'diff' ? ['', ''] : ['']; redraw(true); } }, opts(['diff', 'spread'].map(x => [x, t('op_' + x)]), o.op))),
        field('tpOf', pick(0), o.op === 'diff' && ['−', pick(1)]), ...judge(o, redraw)];
    });
    itemBox.append(...data.items.map(itemCard)); diffBox.append(...data.diffs.map(diffCard));
    const push = (o, list, box, make) => { list.push(o); const el = make(o); box.append(el); if (o.kind) sources(); el.open = true; el.scrollIntoView({ block: 'nearest' }); el.querySelector('input')?.focus(); };
    const add = h('button', { type: 'button', onclick: () => push(blank(fresh()), data.items, itemBox, itemCard) }, '＋ ' + t('tpAddItem')), addDiff = h('button', { type: 'button', onclick: () => push({ key: fresh(), names: { zh: '', sr: '', en: '' }, group: 'bearing', unit: '', op: 'diff', of: ['', ''], judge: null, limit: null, min_delta: null }, data.diffs, diffBox, diffCard) }, '＋ ' + t('tpAddDiff'));
    /** 有问题就打开那一项，说明哪里不对 */
    const problem = (o, key) => { const el = made.get(o)?.el; if (el) { el.open = true; el.scrollIntoView({ block: 'center' }); } return Error(t(key, { x: title(o) })); };
    function verify() {
      if (!LANGS.some(([k]) => names[k])) throw Error(t('tpNeedName')); if (!data.items.length) throw Error(t('tpNeedItem'));
      for (const o of [...data.items, ...data.diffs]) {
        const bad = [...made.get(o).el.querySelectorAll('input')].find(i => { if (i.inputMode === 'decimal') i.onchange(); return !i.checkValidity(); });
        if (bad) { made.get(o).el.open = true; bad.reportValidity(); throw Error(t('badNumber')); }
        if (!LANGS.some(([k]) => o.names[k])) throw problem(o, 'tpNeedName'); if (o.judge && !o.limit) throw problem(o, 'tpNeedLimit');
        if (o.kind && o.kind !== 'bool' && !(o.low < o.high)) throw problem(o, 'tpBadRange'); if (o.of && (o.of.some(x => !data.items.some(i => i.key === x && i.kind !== 'bool' && (o.op === 'diff' || i.multi))) || new Set(o.of).size < o.of.length)) throw problem(o, 'tpNeedOf');
      }
      if (data.items.filter(x => x.tol).length > 4) throw Error(t('tpManyTol'));
    }
    const body = h('div', { class: 'tpEdit' }, item?.ref === 'b:ballmill' && h('p', { class: 'hlWarn' }, t('tpMill')), h('fieldset', { class: 'lbWho', disabled: off }, h('h3', {}, t('lbName')), nameBox(names), h('h3', {}, t('tpMeasured')), itemBox, !off && add, h('h3', {}, t('tpDerived')), diffBox, !off && addDiff), err);
    const d = A.dialog((item ? '' : t('tpNew') + ' ') + say((item || draft).names) || t('tpNew'), body, off ? [[t('close'), 'primary', null]] : [[t('cancel'), '', () => JSON.stringify([data, names]) === start ? undefined : A.ask(t('tpLeave'), t('ok'), true)], [t('save'), 'primary kb-ctrl', async () => {
      err.textContent = '';
      try {
        verify(); const out = { names: clean(names), data: { items: data.items.map(x => ({ ...x, names: clean(x.names) })), diffs: data.diffs.map(x => ({ ...x, names: clean(x.names) })) } };
        const r = !item ? await A.call('/library', { method: 'POST', body: { kind: 'template', audience: null, ...out } }) : await A.call(item.builtin ? '/library/builtin/' + item.ref.slice(2) : '/library/' + item.id, { method: 'PUT', body: { rev: item.rev, ...out } });
        A.toast(t('saved')); Promise.resolve(done(r)).catch(A.fail);
      } catch (e) { err.textContent = e.message; return false; }
    }]]);
    const start = JSON.stringify([data, names]); d.classList.add('wide'); d.oncancel = e => { if (!off && JSON.stringify([data, names]) !== start) { e.preventDefault(); d.querySelector('.foot button').click(); } };
  };

  // ---- 模板列表（智能分析 → 分析模板） ----
  L.page = async (box, here) => {
    const list = h('div', { class: 'tpList' }), top = h('div', { class: 'row gap' });
    let turn = 0; const load = async () => { const mine = ++turn, r = await L.list('template'); if (here() && mine === turn) draw(r); };
    const again = () => load().catch(A.fail);
    function draw({ items, can_create }) {
      top.replaceChildren(h('p', { class: 'muted grow' }, t('tpNote')), can_create && h('button', { class: 'primary', onclick: () => L.edit(null, { names: {}, data: { items: [], diffs: [] } }, again) }, t('tpNew')) || '');
      list.replaceChildren(...items.map(x => {
        const all = [...x.data.items, ...x.data.diffs], name = say(x.names), act = (k, fn, cls) => h('button', { type: 'button', 'data-k': x.ref + k, class: cls || '', onclick: () => Promise.resolve(fn()).catch(A.fail) }, t(k)), was = L.fresh(x);
        const copied = Object.fromEntries(LANGS.map(([k], i) => [k, x.names[k] ? TXT.tpCopyOf[i].replace('{x}', x.names[k].slice(0, 45)) : '']));
        return h('div', { class: 'card tpCard', 'data-ref': x.ref }, h('div', { class: 'row' }, h('b', { class: 'grow' }, name), was && h('span', { class: 'pill warnP' }, t('lbNew')), x.builtin && h('span', { class: 'pill' }, t('tpBuiltin')), x.customized && h('span', { class: 'pill warnP' }, t('tpChanged')), !x.builtin && h('span', { class: 'pill ' + (x.pushed ? 'good' : '') }, t(!x.pushed ? 'tpPrivate' : x.mine || x.can_edit ? 'tpPushed' : 'tpGot'))),
          h('p', { class: 'muted' }, t('tpItems', { x: all.length, y: all.filter(i => i.judge).length }), x.owner ? ` · ${x.owner}` : ''),
          h('div', { class: 'row' }, act(x.can_edit ? 'tpEdit' : 'hlShow', () => { L.look(x); L.edit(x, null, again); }), can_create && act('tpCopy', () => L.edit(null, { names: copied, data: x.data }, again)), x.can_edit && !x.builtin && act('lbPush', () => L.share('template', x, null, again)),
            x.customized && x.can_edit && act('tpReset', async () => { if (!await A.ask(t('tpResetAsk', { x: name }), t('tpReset'), true)) return; await A.call(`/library/builtin/${x.ref.slice(2)}?rev=${x.rev}`, { method: 'DELETE' }); await load(); }),
            x.can_delete && act('del', async () => { if (!await A.ask(t('tpDelAsk', { x: name }), t('del'), true)) return; await A.call(`/library/${x.id}?rev=${x.rev}`, { method: 'DELETE' }); await load(); }, 'danger')));
      }), ...(items.length ? [] : [h('div', { class: 'empty' }, t('tpNone'))]));
    }
    box.replaceChildren(top, list); A.kb.rove(list, 'button'); await load();
  };
})();
