'use strict';
/* ===== cable numbers by workshop and cable kind: Grinding-FOUT-001 =====
   The rules are kept in the register (cableNaming: {areas: {区域: word}, kinds: {kind: code}}). The server works out the whole
   renumbering (POST /api/topology/cable-numbers/preview, backend/app/topology_naming.py); this file shows it, puts the accepted
   result into the register as one undoable step, and gives numbers to connections added later. suggestLinkId and
   cableNumberKind follow the same rules as the server: change both (backend/tests/data/cable_naming_cases.json). */
const OLD_NO = '原编号';
const KIND_LABEL = { outdoor: '室外光缆', intercabinet: '光缆（柜间）', patch: '光跳线', ethernet: '网线', other: '其他' };
const AREA_WORD = /^[A-Za-z][A-Za-z0-9]{0,19}$/, KIND_CODE = /^[A-Z][A-Z0-9]{0,5}$/;
const oldNumbers = l => str(l[OLD_NO]).split('\n').map(x => x.trim()).filter(Boolean);
function cableNumberKind(type) {
  const t = str(type);
  if (t.includes('室外光缆')) return 'outdoor';
  if (t.includes('光缆') && t.includes('柜间')) return 'intercabinet';
  if (t.includes('网线')) return 'ethernet';
  if (t.includes('跳线')) return 'patch';
  return 'other';
}
// old numbers count too: a label still on site must never point to another cable
function nextNumber(prefix) {
  const p = lc(prefix) + '-'; let max = 0;
  for (const l of rows('links')) for (const v of [str(l['线缆编号']), ...oldNumbers(l)]) {
    const id = lc(v.trim()), n = id.startsWith(p) ? id.slice(p.length) : '';
    if (/^\d+$/.test(n)) max = Math.max(max, +n);
  }
  return `${prefix}-${String(max + 1).padStart(3, '0')}`;
}
// number for a new connection; '' = cannot tell yet (type not chosen, area without a word)
function suggestLinkId(a, b, type) {
  const N = S.state.cableNaming;
  if (!N) return suggestOldStyleId(a);
  if (!str(type)) return '';
  const area = str((dev(a) || {})['区域']) || str((dev(b) || {})['区域']);
  const word = str((N.areas || {})[area]), code = str((N.kinds || {})[cableNumberKind(type)]);
  return AREA_WORD.test(word) && KIND_CODE.test(code) ? nextNumber(`${word}-${code}`) : '';
}
// the column with the old numbers stands next to the number; registers never renumbered do not have it
function placeOldNumberCol(st) {
  const s = st.sheets.links;
  if (!s || !s.cols.includes(OLD_NO) && !s.rows.some(r => str(r[OLD_NO]))) return;
  s.cols = s.cols.filter(c => c !== OLD_NO);
  s.cols.splice(s.cols.indexOf('线缆编号') + 1, 0, OLD_NO);
}

const RENUMBER_ISSUE = {
  missing_area_word: ['这些区域还没有填英文名', 'These areas have no English name yet', 'Ove zone još nemaju engleski naziv'],
  invalid_word: ['英文名只能用字母和数字，以字母开头，最多 20 个字', 'Names: letters and digits only, starting with a letter, 20 at most', 'Naziv: samo slova i cifre, prvo slovo, najviše 20'],
  invalid_kind_code: ['类别代码只能用大写字母和数字，以字母开头，最多 6 个字', 'Type codes: capital letters and digits, starting with a letter, 6 at most', 'Oznaka vrste: velika slova i cifre, prvo slovo, najviše 6'],
  duplicate_kind_code: ['两种线缆不能用同一个代码', 'Two cable types cannot share a code', 'Dve vrste kabla ne mogu imati istu oznaku'],
  missing_area: ['两端都找不到区域，编号不变', 'No area at either end, number kept', 'Nema zone ni na jednom kraju, broj ostaje'],
  area_fallback: ['A 端没有区域，按 B 端算', 'End A has no area, end B is used', 'Kraj A nema zonu, uzima se kraj B'],
  unknown_type: ['线缆类型分不清，归到“其他”', 'Cable type unclear, counted as “other”', 'Vrsta kabla nije jasna, svrstano u „ostalo”'],
  duplicate_old: ['几条线共用同一个旧编号，已分成不同的新编号', 'Several cables share one old number; each gets its own', 'Više kablova ima isti stari broj; svaki dobija svoj'],
  ambiguous_check: ['待核对清单里的编号对应几条线，没有改，请人工核对', 'A field check refers to a number used by several cables; not changed, check by hand', 'Stavka za proveru ima broj koji koristi više kablova; nije menjano, proverite ručno'],
  unmatched_check: ['待核对清单里的编号在连接表里找不到，没有改', 'A field check has a number not in the connections; not changed', 'Broj iz stavke za proveru ne postoji u vezama; nije menjano'],
  shared_prefix: ['几个区域用同一个英文名，流水号合在一起排', 'Areas sharing a name are numbered together', 'Zone sa istim nazivom imaju zajedničko brojanje'],
  empty_number: ['原来没有编号，已补上', 'Had no number, now gets one', 'Nije imao broj, sada ga dobija'],
};
const issueText = code => RENUMBER_ISSUE[code] ? L3(...RENUMBER_ISSUE[code]) : code;
const KIND_NAMES = {
  zh: KIND_LABEL,
  en: { outdoor: 'Outdoor fibre cable', intercabinet: 'Fibre cable between cabinets', patch: 'Fibre patch cord', ethernet: 'Ethernet cable', other: 'Other' },
  sr: { outdoor: 'Spoljni optički kabl', intercabinet: 'Optički kabl između ormara', patch: 'Optički spojni kabl', ethernet: 'Mrežni kabl', other: 'Ostalo' },
};
const kindName = (k, lang = LANG) => KIND_NAMES[lang][k];

/* ---------- renumber dialog (only inside the system: the server does the arithmetic) ---------- */
async function openRenumber() {
  const at = S.changes, wrap = document.createElement('div'); wrap.className = 'renum'; wrap.dataset.raw = '1';
  let P; try { P = await HOST.cableNumbers(S.state, null); } catch (e) { renumberFailed(e); return; }
  const naming = P.naming; let okBtn = null, seq = 0, timer = 0, stale = false;
  wrap.innerHTML = `<p>${esc(L3('编号 = 车间英文名 - 线缆类别 - 流水号，车间看 A 端设备的区域。旧编号留在“原编号”列，按旧编号照样能搜到。',
    'Number = workshop name - cable type - serial number; the workshop is the area of end A. Old numbers stay in the “Old no.” column and can still be searched.',
    'Broj = naziv pogona - vrsta kabla - redni broj; pogon je zona kraja A. Stari brojevi ostaju u koloni „Stari broj” i mogu se tražiti.'))}</p>
    <div class="renum-rules"><div><h4>${esc(L3('车间（区域）', 'Workshops (areas)', 'Pogoni (zone)'))}</h4><div class="renum-list">${Object.keys(naming.areas).map((a, i) =>
      `<label for="rnA${i}">${esc(disp('devices', '区域', a))}</label><input id="rnA${i}" class="mono" data-area="${esc(a)}" maxlength="20" autocomplete="off" value="${esc(naming.areas[a])}">`).join('')}</div></div>
    <div><h4>${esc(L3('线缆类别', 'Cable types', 'Vrste kablova'))}</h4><div class="renum-list">${Object.keys(KIND_LABEL).map(k =>
      `<label for="rnK-${k}">${esc(kindName(k))}</label><input id="rnK-${k}" class="mono" data-kind="${k}" maxlength="6" autocomplete="off" value="${esc(naming.kinds[k])}">`).join('')}</div><p class="renum-note">${esc(L3('以上为本厂线缆编号约定，可按需要修改。', 'These codes are a plant convention; change them if needed.', 'Ove oznake su interno pravilo fabrike; po potrebi ih promenite.'))}</p></div></div>
    <div class="renum-sum" aria-live="polite"></div><div class="renum-issues"></div>
    <div class="renum-prev"></div>`;
  const draw = () => {
    const s = P.summary, bad = P.issues.filter(x => x.severity === 'error'), n = new Map();
    for (const x of P.issues) { const k = x.severity + '|' + x.code; if (!n.has(k)) n.set(k, []); n.get(k).push(x.sheet === 'kinds' ? kindName(x.value) : x.sheet === 'areas' ? disp('devices', '区域', x.value) : str(x.value)); }
    $('.renum-sum', wrap).innerHTML = L3(`共 ${s.total} 条线，<b>${s.changed}</b> 条改编号，${s.unchanged} 条不变，${s.skipped} 条跳过；待核对清单同步改 ${s.checks_changed} 条`,
      `${s.total} cables: <b>${s.changed}</b> renumbered, ${s.unchanged} unchanged, ${s.skipped} skipped; ${s.checks_changed} field checks updated`,
      `Kablova: ${s.total}; <b>${s.changed}</b> dobija novi broj, ${s.unchanged} bez izmene, ${s.skipped} preskočeno; stavki za proveru izmenjeno: ${s.checks_changed}`);
    $('.renum-issues', wrap).innerHTML = [...n].sort((a, b) => a[0].localeCompare(b[0])).map(([k, v]) => {
      const [sev, code] = k.split('|'), vals = [...new Set(v.filter(Boolean))];
      return `<div class="${sev}">${esc(issueText(code))} (${v.length})${vals.length ? `: ${esc(vals.slice(0, 6).join(', '))}${vals.length > 6 ? ' …' : ''}` : ''}</div>`;
    }).join('');
    const list = P.links.filter(l => l.status === 'changed'), byId = new Map(rows('links').map(l => [l._id, l]));
    $('.renum-prev', wrap).innerHTML = `<table class="dict-t"><thead><tr><th>${esc(L3('旧编号', 'Old no.', 'Stari broj'))}</th><th>${esc(L3('新编号', 'New no.', 'Novi broj'))}</th><th>${esc(T('线缆类型'))}</th><th>${esc(L3('两端', 'Ends', 'Krajevi'))}</th></tr></thead><tbody>${
      list.map(x => { const l = byId.get(x.id) || {}; return `<tr><td class="mono">${esc(x.old || '–')}</td><td class="mono"><b>${esc(x.new)}</b></td><td>${esc(disp('links', '线缆类型', l['线缆类型']))}</td><td>${esc(nmEn(l['A端设备']))} <span class="mono">${esc(nmEn(l['A端端口']))}</span> → ${esc(nmEn(l['B端设备']))} <span class="mono">${esc(nmEn(l['B端端口']))}</span></td></tr>`; }).join('')
      || `<tr><td colspan="4">${esc(L3('没有要改的编号', 'Nothing to renumber', 'Nema šta da se menja'))}</td></tr>`}</tbody></table>`;
    $$('input', wrap).forEach(el => { const v = el.dataset.area ?? el.dataset.kind; el.classList.toggle('bad', bad.some(x => x.value === v)); });
    // rules alone are worth keeping too: connections added later follow them
    const changedRules = JSON.stringify(P.naming) !== JSON.stringify(S.state.cableNaming);
    if (okBtn) okBtn.disabled = stale || !P.can_apply || !(s.changed || s.checks_changed || changedRules);
  };
  const refresh = async () => {
    const mine = ++seq;
    try { const r = await HOST.cableNumbers(S.state, naming); if (mine !== seq) return; P = r; stale = false; draw(); }
    catch (e) { if (mine === seq) renumberFailed(e); }
  };
  wrap.addEventListener('input', e => {
    const t = e.target;
    if (t.dataset.area != null) naming.areas[t.dataset.area] = t.value.trim();
    else if (t.dataset.kind) { const p = t.selectionStart; t.value = t.value.toUpperCase(); t.setSelectionRange(p, p); naming.kinds[t.dataset.kind] = t.value.trim(); }
    else return;
    seq++; // an answer still on its way belongs to the rules before this change
    stale = true; if (okBtn) okBtn.disabled = true; clearTimeout(timer); timer = setTimeout(refresh, 400);
  });
  openModal({
    title: L3('线缆重新编号', 'Renumber cables', 'Nova numeracija kablova'), body: wrap, wide: true,
    onOpen: () => { okBtn = $('#mFoot .btn.primary'); draw(); },
    buttons: [{ label: '取消', onClick: () => clearTimeout(timer) }, { label: L3('应用', 'Apply', 'Primeni'), primary: true, onClick: () => {
      if (stale || !P.can_apply) return false;
      if (S.changes !== at) { toast(L3('台账刚才有改动，请重新打开再试。', 'The register has changed meanwhile; open this again.', 'Evidencija je u međuvremenu izmenjena; otvorite ponovo.'), true); return; }
      applyRenumber(P);
    } }],
  });
}
function applyRenumber(P) {
  const next = JSON.parse(JSON.stringify(S.state));
  next.cableNaming = P.naming;
  const links = new Map(next.sheets.links.rows.map(r => [r._id, r])), checks = new Map(next.sheets.checks.rows.map(r => [r._id, r]));
  for (const x of P.links) if (x.status === 'changed') Object.assign(links.get(x.id), { '线缆编号': x.new, [OLD_NO]: x.previous });
  for (const x of P.checks) checks.get(x.id)['线缆编号'] = x.new;
  placeOldNumberCol(next);
  commit([{ t: 'replace', old: JSON.stringify(S.state), val: JSON.stringify(next) }], '线缆重新编号');
  toast(L3('编号已改好，记得点“保存”', 'Numbers changed; remember to Save', 'Brojevi su promenjeni; ne zaboravite „Sačuvaj”'));
}
function renumberFailed(e) {
  toast(e.status === 401 ? T('登录已过期，请重新登录后再保存。') : e.status === 403 ? T('你只有查看权限，不能修改。')
    : e.status ? L3('算不出新编号：', 'Could not work out the numbers: ', 'Brojevi nisu izračunati: ') + e.message : L3('网络不通，请稍后再试。', 'No connection, try again later.', 'Nema veze, pokušajte kasnije.'), true);
}
