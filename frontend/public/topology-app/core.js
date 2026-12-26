'use strict';
/* ===== core: state, indexes, checks, ports, transactions ===== */
const S = {
  state: null,            // {meta, sheets:{devices,links,checks,routes}, options, drawing, aliases, layout, nid}
  idx: null,
  dirty: false, changes: 0,
  undo: [], redo: [],
  templateB64: null, templateDirty: false,
  cap: { artifact: null, downloads: null },
  canSave: false, readOnlyReason: '',
};
const coll = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const str = v => (v === null || v === undefined) ? '' : String(v);
const lc = v => str(v).toLowerCase();

const SHEET_KEYS = ['devices', 'links', 'checks', 'routes', 'ips'];
const SHEET_TITLE = { devices: '设备清单', links: '连接表', checks: '待核对清单', routes: '光缆去向', ips: 'IP 地址表' };
// Column specs by header name (header order itself comes from the data / template)
const COLSPEC = {
  devices: {
    '设备名': { w: 250, req: true }, '别名': { w: 150 }, '类型': { sel: '设备类型', w: 96 }, '区域': { sel: '区域', w: 140 },
    '柜号': { combo: 'cabinets', w: 110 }, 'U位': { w: 56 }, '端口配置': { w: 260, long: true, help: '写法：01–24口；光口1–4；X1P1、X2P1（“–”表示范围，“；”分组）' },
    '连接数': { computed: true }, '备注': { w: 320, long: true },
  },
  links: {
    '线缆编号': { w: 150, mono: true }, '原编号': { computed: true, w: 110, mono: true }, 'A端设备': { combo: 'devices', w: 230, dev: true }, 'A端端口': { combo: 'portsA', w: 100, mono: true },
    'B端设备': { combo: 'devices', w: 230, dev: true }, 'B端端口': { combo: 'portsB', w: 100, mono: true },
    '线缆类型': { sel: '线缆类型', w: 150 }, '状态': { sel: '状态', w: 72 }, '备注': { w: 320, long: true }, '检查': { computed: true }, '来源': { w: 220, long: true },
  },
  checks: {
    '序号': { w: 48, num: true }, '区域': { sel: '区域', w: 130 }, '类别': { sel: '核对类别', w: 120 }, '位置': { w: 230 },
    '现在的记录 / 问题': { w: 340, long: true }, '图表里的处理': { sel: '图表处理', w: 160, long: true }, '线缆编号': { combo: 'linkIds', w: 150, mono: true },
    '现场核对结果': { w: 220, long: true }, '核对日期': { w: 100, date: true }, '备注': { w: 240, long: true },
  },
  routes: {
    '层级': { sel: '光缆层级', w: 140 }, '起点': { combo: 'devices', w: 210 }, '光缆 / 芯数': { w: 100 }, '终点': { w: 260, long: true },
    '终点对应本表区域': { sel: '区域', w: 140 }, '说明': { w: 300, long: true }, '状态': { sel: '去向状态', w: 72 }, '来源': { w: 200, long: true },
  },
  ips: {
    'IP 地址': { w: 130, req: true, mono: true, help: '例如 192.168.1.5' }, '对应设备': { combo: 'devices', w: 230, dev: true }, '用途 / 名称': { w: 180 }, '区域': { sel: '区域', w: 130 },
    '位置': { w: 140 }, '子网掩码': { w: 120, mono: true }, '网关': { w: 120, mono: true }, 'MAC 地址': { w: 140, mono: true }, '状态': { sel: 'IP状态', w: 76 }, '检查': { computed: true }, '备注': { w: 260, long: true },
  },
};
const spec = (sheet, col) => (COLSPEC[sheet] && COLSPEC[sheet][col]) || { w: 140 };
const rows = k => S.state.sheets[k].rows;
const cols = k => S.state.sheets[k].cols;
const editCols = k => cols(k).filter(c => !spec(k, c).computed);

function newId() { S.state.nid = (S.state.nid || 0) + 1; return 'r' + S.state.nid; }
function blankRow(sheet) { const r = { _id: newId() }; editCols(sheet).forEach(c => r[c] = ''); return r; }

/* ---------- ports ---------- */
const PORT_RE = /^(\d+)口(.*)$/;
function portAtoms(p) {
  p = str(p).trim();
  if (!p || p === '未记录') return [];
  if (/^[A-Za-z][\w-]*(\/\d+)+$|^\d+(\/\d+){2,}$/.test(p)) return [p]; // GE1/0/1、1/0/1 是一个端口的名字，不是几个端口
  if (p.includes('/')) {
    const m = p.match(/^(\d+)\/(\d+)口(.*)$/);
    if (m) return [m[1] + '口' + m[3], m[2] + '口' + m[3]];
    return p.split('/').map(s => s.trim()).filter(Boolean);
  }
  return [p];
}
function expandNums(list, width) {
  const out = [];
  for (const part of list.split(/[、,，]/)) {
    const t = part.trim(); if (!t) continue;
    const m = t.match(/^(\d+)\s*[–\-~～]\s*(\d+)$/);
    if (m) {
      const a = +m[1], b = +m[2], w = Math.max(m[1].length, width);
      if (b >= a && b - a < 400) for (let i = a; i <= b; i++) out.push(String(i).padStart(w, '0'));
    } else if (/^\d+$/.test(t)) out.push(t.padStart(width, '0'));
  }
  return out;
}
// parse 端口配置 text into ordered list of port atoms
function parsePortConfig(txt) {
  let t = str(txt).replace(/^表中记录\s*/, '').trim();
  if (!t) return [];
  const out = [];
  for (let seg of t.split(/[；;]/)) {
    seg = seg.replace(/[（(]\d+个[)）]\s*$/, '').trim();
    if (!seg) continue;
    const m = seg.match(/^([\d、,，\s–\-~～]+)口(\(.+?\)|（.+?）)?$/);
    if (m) {
      const suf = (m[2] || '').replace('（', '(').replace('）', ')');
      expandNums(m[1], 2).forEach(n => out.push(n + '口' + suf));
      continue;
    }
    for (let item of seg.split(/[、,，]/)) {
      item = item.trim(); if (!item) continue;
      const r = item.match(/^(.*?[^\d])(\d+)\s*–\s*(\d+)$/); // 光口1–4
      if (r) { for (let i = +r[2]; i <= +r[3] && i - +r[2] < 100; i++) out.push(r[1] + i); }
      else out.push(item);
    }
  }
  return [...new Set(out)];
}
function cableKind(t) {
  t = str(t);
  if (t.includes('光')) return 'fiber';
  if (t.includes('网线')) return 'copper';
  return 'other';
}
// 备注 mentions like “10口 不亮灯” → flags per port
function portFlags(note) {
  const f = {};
  const re = /(\d{2}口(?:\([^)]*\))?)\s*(不亮灯|未使用|？？|\?\?|不连接|打不通|测不到|待查)/g;
  let m; while ((m = re.exec(str(note)))) f[m[1]] = m[2];
  return f;
}

/* ---------- index ---------- */
// 端口本身是光口还是电口（只看设备类型和端口写法，不看接了什么线）；看不出来 = ''
function portMedia(d, atom, declared) {
  const type = str(d['类型']), m = str(atom).match(PORT_RE), q = m ? m[2] : '';
  if (type === 'ODF' || /光|SFP|QSFP/i.test(q || (m ? '' : atom))) return 'fiber';
  if (/电|RJ/i.test(q || (m ? '' : atom))) return 'copper';
  return type === '交换机' && m && (declared || new Set(parsePortConfig(d['端口配置']))).has(atom) ? 'copper' : '';
}
// 查占用按一个个端口算：01/02口 占 01口 和 02口
const portUseKeys = p => [...new Set(portAtoms(p).map(lc))];
function countPorts(use, l) {
  for (const s of ['A', 'B']) {
    const n = lc(l[s + '端设备']), p = l[s + '端端口']; if (!n || !str(p)) continue;
    for (const a of portUseKeys(p)) { const k = n + '\u0001' + a; use.set(k, (use.get(k) || 0) + 1); }
  }
}
function rebuildIndex() {
  const st = S.state, D = rows('devices'), L = rows('links');
  const devByName = new Map(), devNameCount = new Map();
  for (const d of D) {
    const k = lc(d['设备名']); if (!k) continue;
    devNameCount.set(k, (devNameCount.get(k) || 0) + 1);
    if (!devByName.has(k)) devByName.set(k, d);
  }
  const linksByDev = new Map(), portUse = new Map(), idCount = new Map();
  const add = (m, k, v) => { let a = m.get(k); if (!a) m.set(k, a = []); a.push(v); };
  for (const l of L) {
    const a = lc(l['A端设备']), b = lc(l['B端设备']);
    if (a) add(linksByDev, a, l);
    if (b && b !== a) add(linksByDev, b, l);
    countPorts(portUse, l);
    const id = lc(l['线缆编号']); if (id) idCount.set(id, (idCount.get(id) || 0) + 1);
  }
  const check = new Map();
  for (const l of L) check.set(l._id, checkLink(l, devByName, portUse, idCount));
  for (const [id, v] of ipChecks(rows('ips'), devByName)) check.set(id, v);
  const connCount = new Map();
  for (const d of D) { const k = lc(d['设备名']); connCount.set(d._id, k ? (linksByDev.get(k) || []).reduce((n, l) => n + (lc(l['A端设备']) === k) + (lc(l['B端设备']) === k), 0) : ''); }
  const areas = [...new Set([...(st.options['区域'] || []), ...D.map(d => str(d['区域'])).filter(Boolean)])];
  S.idx = { devByName, devNameCount, linksByDev, portUse, idCount, check, connCount, areas };
  DT = null;
}
function checkLink(l, devByName, portUse, idCount) {
  const A = str(l['线缆编号']), B = str(l['A端设备']), C = str(l['A端端口']), Dd = str(l['B端设备']), E = str(l['B端端口']);
  if (!A && !B && !C && !Dd && !E) return '';
  if (!B || !C || !Dd || !E) return '两端信息不全';
  const da = devByName.get(lc(B)), db = devByName.get(lc(Dd));
  if (!da) return 'A端设备不在清单';
  if (!db) return 'B端设备不在清单';
  const lim = d => str(d['类型']) === 'ODF' ? 2 : 1, over = (d, n, p) => portUseKeys(p).some(a => (portUse.get(lc(n) + '\u0001' + a) || 0) > lim(d));
  if (over(da, B, C)) return 'A端端口重复';
  if (over(db, Dd, E)) return 'B端端口重复';
  if (A && (idCount.get(lc(A)) || 0) > 1) return '编号重复';
  return 'OK';
}
const dev = name => S.idx.devByName.get(lc(name));
const linksOf = name => S.idx.linksByDev.get(lc(name)) || [];
function devPorts(d) {
  const name = lc(d['设备名']);
  const declared = parsePortConfig(d['端口配置']);
  const used = [];
  for (const l of linksOf(d['设备名'])) {
    if (lc(l['A端设备']) === name) used.push(...portAtoms(l['A端端口']));
    if (lc(l['B端设备']) === name) used.push(...portAtoms(l['B端端口']));
  }
  const seen = new Set(declared.map(lc)); // 大小写不同（ge1/0/1、GE1/0/1）是同一个端口
  const extra = used.filter(p => !seen.has(lc(p)) && seen.add(lc(p))).sort(coll.compare);
  return [...declared, ...extra];
}
// links touching a given (device, atom); returns [{link, side:'A'|'B', other:{dev,port}}]
function linksAtPort(devName, atom) {
  const k = lc(devName), out = [];
  for (const l of linksOf(devName)) {
    for (const side of ['A', 'B']) {
      if (lc(l[side + '端设备']) !== k) continue;
      const p = l[side + '端端口'];
      if (atom === null ? str(p) === '未记录' : portAtoms(p).some(a => lc(a) === lc(atom))) {
        const o = side === 'A' ? 'B' : 'A';
        out.push({ link: l, side, other: { dev: str(l[o + '端设备']), port: str(l[o + '端端口']) } });
      }
    }
  }
  return out;
}
function shortName(d) {
  const n = str(d['设备名']), parts = n.split('/');
  if (d['柜号'] && parts.length >= 3) return parts.slice(2).join('/');
  if (parts.length >= 2) return parts.slice(1).join('/');
  return n;
}
function areaShort(a) { return str(a).replace(/^(一车间|二车间)-/, ''); }

/* ---------- transactions & undo ---------- */
function applyOps(ops, reverse) {
  const list = reverse ? [...ops].reverse() : ops;
  for (const op of list) {
    const R = op.sheet ? rows(op.sheet) : null;
    if (op.t === 'set') {
      const r = R.find(x => x._id === op.id); if (r) r[op.col] = reverse ? op.old : op.val;
    } else if (op.t === 'ins' || op.t === 'del') {
      const insert = (op.t === 'ins') !== !!reverse;
      if (insert) R.splice(Math.min(op.index, R.length), 0, op.row);
      else { const i = R.findIndex(x => x._id === op.row._id); if (i >= 0) R.splice(i, 1); }
    } else if (op.t === 'meta') {
      const v = reverse ? op.old : op.val; S.state[op.key] = JSON.parse(v);
    } else if (op.t === 'replace') {
      const v = JSON.parse(reverse ? op.old : op.val); const nid = S.state.nid;
      const history=S.state.saveHistory;
      S.state=v;
      S.state.saveHistory=history;
      S.state.nid=Math.max(nid,v.nid||0);
      S.state.meta={...S.state.meta,savedAt:S.loadedSavedAt};
      S.state.lang=ledgerDefaultLanguage(S.state);
      // Imported or restored tables may use new row IDs.
      for(const c of Object.values(ROW_SELECTION))c.ids.clear();
    }
  }
}
function commit(ops, label) {
  if (!ops.length) return;
  if (S.readOnlyHard) { toast(T(S.readOnlyReason || '你只有查看权限，不能修改。'), true); return; }
  applyOps(ops, false);
  S.undo.push({ ops, label }); if (S.undo.length > 200) S.undo.shift();
  S.redo = [];
  afterChange(label);
}
function undo() { const tx = S.undo.pop(); if (!tx) return; applyOps(tx.ops, true); S.redo.push(tx); afterChange('撤销：' + tx.label); }
function redo() { const tx = S.redo.pop(); if (!tx) return; applyOps(tx.ops, false); S.undo.push(tx); afterChange('重做：' + tx.label); }
let afterChangeHook = () => {};
function afterChange(label) {
  S.dirty = true; S.changes++;
  rebuildIndex();
  afterChangeHook(label);
}
// set a cell, with rename cascade for device names
function setCellOps(sheet, row, col, val) {
  const old = row[col];
  if (str(old) === str(val)) return [];
  const ops = [{ t: 'set', sheet, id: row._id, col, old, val }];
  if (sheet === 'devices' && col === '设备名' && str(old)) {
    const ko = lc(old);
    // only cascade if no other device still carries the old name
    const others = rows('devices').filter(d => d !== row && lc(d['设备名']) === ko).length;
    if (!others) {
      for (const l of rows('links')) for (const c of ['A端设备', 'B端设备']) if (lc(l[c]) === ko) ops.push({ t: 'set', sheet: 'links', id: l._id, col: c, old: l[c], val });
      for (const r of rows('routes')) for (const c of ['起点', '终点']) if (lc(r[c]) === ko) ops.push({ t: 'set', sheet: 'routes', id: r._id, col: c, old: r[c], val });
      for (const r of ipsOf(old)) ops.push({ t: 'set', sheet: 'ips', id: r._id, col: '对应设备', old: r['对应设备'], val });
    }
  }
  return ops;
}
// registers without numbering rules (cable.js): the prefix this area uses most, plus one
function suggestOldStyleId(devName) {
  const d = dev(devName); const area = d && d['区域'];
  const pref = new Map(); let maxN = new Map(), width = new Map();
  for (const l of rows('links')) {
    const m = str(l['线缆编号']).match(/^([A-Za-z0-9]+-)(\d+)$/); if (!m) continue;
    const ad = dev(l['A端设备']);
    if (area && ad && ad['区域'] === area) pref.set(m[1], (pref.get(m[1]) || 0) + 1);
    maxN.set(m[1], Math.max(maxN.get(m[1]) || 0, +m[2])); width.set(m[1], m[2].length);
  }
  let best = null, bc = 0; for (const [p, c] of pref) if (c > bc) { best = p; bc = c; }
  if (!best) return '';
  return best + String((maxN.get(best) || 0) + 1).padStart(width.get(best) || 3, '0');
}
function optionList(sheet, col, row) {
  const sp = spec(sheet, col);
  if (sp.sel) return S.state.options[sp.sel] || [];
  if (sp.selList) return sp.selList;
  if (sp.combo === 'devices') return rows('devices').map(d => str(d['设备名'])).filter(Boolean);
  if (sp.combo === 'cabinets') {
    const a = row && row['区域'];
    return a ? cabinetNames(a) : [...new Set(existingAreas().flatMap(cabinetNames))].sort(coll.compare);
  }
  if (sp.combo === 'portsA' || sp.combo === 'portsB') {
    const side = sp.combo === 'portsA' ? 'A' : 'B';
    const d = row && dev(row[side + '端设备']);
    if (!d) return ['未记录'];
    const ports = devPorts(d);
    const free = ports.filter(p => !linksAtPort(d['设备名'], p).length);
    return [...free, ...ports.filter(p => !free.includes(p)), '未记录'];
  }
  if (sp.combo === 'linkIds') return rows('links').map(l => str(l['线缆编号'])).filter(Boolean);
  if (sp.combo === 'col') return [...new Set(rows(sheet).map(r => str(r[col])).filter(Boolean))].sort(coll.compare);
  return [];
}
function drawOpt(item, dflt = true) {
  const r = (S.state.drawing || []).find(x => str(x['项目']).includes(item));
  if (!r) return dflt;
  const v = str(r['选择']); if (v === '是') return true; if (v === '否') return false; return dflt;
}

/* ---------- device templates and locations ---------- */
const TEMPLATE_COLS = ['名称', '英文名称', '类型', '端口配置', '简称'];
const PREFIX_COLS = ['区域', '区域前缀'];
const DEFAULT_TEMPLATES = [
  ["12口 OFD","12-port OFD","ODF","01–12口","OFD"],
  ["PLC 双网口","PLC with two Ethernet ports","PLC","X1P1、X1P2","PLC"],
  ["收发器（光+两个电口）","Media converter (1 fibre + 2 copper)","光纤收发器","光口、电口1、电口2","FT"],
  ["24口 OFD（24口并排）","24-port OFD (single row)","ODF","01–24口","OFD"],
  ["24口 OFD（12口在上，12口在下）","24-port OFD (two rows of 12)","ODF","01–12口(上)；01–12口(下)","OFD"],
  ["8口交换机（6电+2光）","8-port switch (6 copper + 2 fibre)","交换机","01–06口；07–08口(光)","Switch"],
  ["10口交换机（8电+2光）","10-port switch (8 copper + 2 fibre)","交换机","01–08口；09–10口(光)","Switch"],
  ["14口交换机（二车间PLC柜，10电+4光）","14-port switch (Workshop 2 PLC cabinet, 10 copper + 4 fibre)","交换机","01–10口；11–14口(光)","Switch"],
  ["16口交换机（12电+4光）","16-port switch (12 copper + 4 fibre)","交换机","01–12口；13–16口(光)","Switch"],
  ["24口交换机（16电+8光）","24-port switch (16 copper + 8 fibre)","交换机","09–24口；01–08口(光)","Switch"],
  ["28口交换机（01–04光，05–28电）","28-port switch (01–04 fibre, 05–28 copper)","交换机","01–04口(光)；05–28口","Switch"],
  ["28口交换机（01–24电，25–28光）","28-port switch (01–24 copper, 25–28 fibre)","交换机","01–24口；25–28口(光)","Switch"],
  ["32口交换机（01–24电，25–32光）","32-port switch (01–24 copper, 25–32 fibre)","交换机","01–24口；25–32口(光)","Switch"],
  ["48口电交换机（00–47）","48-port copper switch (00–47)","交换机","00–47口","Switch"],
  ["48口光交换机（00–47）","48-port fibre switch (00–47)","交换机","00–47口(光)","Switch"],
  ["48电+4光交换机（光口单独编号）","48 copper + 4 fibre switch (separate optical numbering)","交换机","01–48口；光口1；光口2；光口3；光口4","Switch"],
  ["8口交换机（8电）","8-port copper switch","交换机","01–08口","Switch"],
  ["收发器（01–02电，03光）","Media converter (01–02 copper, 03 fibre)","光纤收发器","01–02口；03口(光)","FT"],
  ["收发器（光口1/2 + 电口）","Media converter (optical ports 1/2 and copper)","光纤收发器","光口1、光口2、电口","FT"],
  ["收发器（光口收/发 + 电口）","Media converter (optical RX/TX and copper)","光纤收发器","光口(出)、光口(进)、电口","FT"],
  ["48电+4光交换机（光口49–52）","48 copper + 4 fibre switch (49–52 fibre)","交换机","01–48口；49–52口(光)","Switch"],
  ["48口 OFD","48-port OFD","ODF","01–48口","OFD"],
];
const recordOf = (keys, values) => Object.fromEntries(keys.map((k, i) => [k, values[i] ?? '']));
function ensureDeviceLists(st) {
  if (!Array.isArray(st.templates)) st.templates = DEFAULT_TEMPLATES.map(r => recordOf(TEMPLATE_COLS, r));
  if (!st.areaPrefix || Array.isArray(st.areaPrefix)) {
    const counts = new Map();
    for (const d of st.sheets.devices.rows) {
      const area = str(d['区域']), [prefix, rest] = str(d['设备名']).split('/');
      if (!area || !prefix || !rest) continue;
      if (!counts.has(area)) counts.set(area, new Map());
      const m = counts.get(area);
      m.set(prefix, (m.get(prefix) || 0) + 1);
    }
    st.areaPrefix = Object.fromEntries([...counts].map(([area, m]) => [area, [...m].sort((a, b) => b[1] - a[1])[0][0]]));
  }
  if (!Array.isArray(st.cabinets)) st.cabinets = [];
}
const deviceMeta = (key, val) => ({ t: 'meta', key, old: JSON.stringify(S.state[key]), val: JSON.stringify(val) });
const prefixOf = a => Object.hasOwn(S.state.areaPrefix, a) ? S.state.areaPrefix[a] : '';
const devicePlace = (p, c) => [p, c].filter(Boolean).join('/');
const templateLabel = t => LANG !== 'zh' ? t['英文名称'] || t['名称'] : t['名称'];
const deviceNameTaken = (n, row) => rows('devices').some(d => d !== row && lc(str(d['设备名']).trim()) === lc(str(n).trim()));
function existingAreas() {
  return [...new Set([...(S.state.options['区域'] || []), ...rows('devices').map(d => d['区域'])].filter(Boolean))];
}
function cabinetNames(area) {
  return [...new Set([...rows('devices'), ...S.state.cabinets].filter(d => d['区域'] === area)
    .map(d => str(d['柜号'])).filter(Boolean))].sort(coll.compare);
}
function suggestDeviceName(area, prefix, cab, t, type) {
  if (!area || !prefix || !t) return '';
  const stem = devicePlace(prefix, cab);
  let max = 0;
  for (const d of rows('devices')) {
    if (d['区域'] !== area || str(d['柜号']) !== cab || d['类型'] !== type) continue;
    const m = str(d['设备名']).split('/').pop().match(/^(\d{1,12})#/);
    if (m) max = Math.max(max, +m[1]);
  }
  let n = max + 1;
  while (deviceNameTaken(`${stem}/${n}#${t['简称']}`)) n++;
  return `${stem}/${n}#${t['简称']}`;
}
function isDeviceIp(v) {
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(v)) return v.split('.').every(n => +n <= 255);
  if (!v.includes(':') || /[/?#@\[\]%]/.test(v)) return false;
  try { return new URL(`http://[${v}]/`).hostname.startsWith('['); } catch (_) { return false; }
}
const templateOnlyDevice = type => ['ODF', '交换机'].includes(type);

function matchingDeviceTemplate(type, config, catalog = S.state.templates) {
  const key = templatePortKey(config);
  return catalog.find(t => t['类型'] === type && templatePortKey(t['端口配置']) === key);
}

function lostDeviceTemplate(catalog) {
  return rows('devices').find(d => templateOnlyDevice(d['类型'])
    && matchingDeviceTemplate(d['类型'], d['端口配置'])
    && !matchingDeviceTemplate(d['类型'], d['端口配置'], catalog));
}

function templateSocket(port, type) {
  const p = port.normalize('NFKC').trim();
  const named = p.match(/^(光|电)口(\d+)?$/);
  if (named) return { number:named[2] ? +named[2] : null, bank:'', media:named[1]==='光' ? 'fiber' : 'copper' };
  const numeric = p.match(/^(\d+)#?口(?:\((上|下|光|电)\))?$/);
  if (!numeric) return null;
  const suffix = numeric[2] || '';
  const media = suffix === '光' || type === 'ODF' ? 'fiber' : suffix === '电' || type === '交换机' ? 'copper' : '';
  return { number:+numeric[1], bank:/[上下]/.test(suffix) ? suffix : '', media };
}

function templatePortRefs(device, links) {
  const name = lc(device['设备名']);
  if (!name) return [];
  return links.flatMap(l => ['A','B'].filter(s => lc(l[s+'端设备'])===name).map(s => {
    const col = s+'端端口';
    return { row:l, col, raw:str(l[col]), atoms:portAtoms(l[col]), cable:cableKind(l['线缆类型']) };
  })).filter(r => r.atoms.length);
}

/* 并排编号的配线架（01–24口）改成上下两块（01–12口(上)；01–12口(下)）：
   原 01–12 口进选定的一块，原 13–24 口减 12 进另一块。返回每块口数 k，不符合时返回 null。 */
const STACK_SPLIT_KEY = '__stack_split__';
function stackSplitInfo(oldConfig, newConfig) {
  const before = parsePortConfig(oldConfig), after = parsePortConfig(newConfig);
  const n = before.length;
  if (n < 2 || n % 2 || after.length !== n) return null;
  if (!before.every((p, i) => p === String(i + 1).padStart(2, '0') + '口')) return null;
  const k = n / 2, banks = { 上: new Set(), 下: new Set() };
  for (const p of after) {
    const m = p.match(/^(\d{2,})口\((上|下)\)$/);
    if (!m || +m[1] < 1 || +m[1] > k) return null;
    banks[m[2]].add(+m[1]);
  }
  return banks.上.size === k && banks.下.size === k ? { k } : null;
}
function stackSplitPort(atom, k, bank) {
  const m = str(atom).match(/^(\d+)口$/);
  if (!m || +m[1] < 1 || +m[1] > 2 * k) return null;
  const n = +m[1], other = bank === '上' ? '下' : '上';
  return n <= k ? String(n).padStart(2, '0') + '口(' + bank + ')' : String(n - k).padStart(2, '0') + '口(' + other + ')';
}
function stackSplitLabels(k) {
  const hi = `${String(k + 1).padStart(2, '0')}–${String(2 * k).padStart(2, '0')}`;
  const lo = `01–${String(k).padStart(2, '0')}`;
  return LANG === 'sr' ? { label: `Stari portovi ${lo} su na`, 上: `Gornji panel (stari ${hi} minus ${k} → donji)`, 下: `Donji panel (stari ${hi} minus ${k} → gornji)` } : LANG === 'en'
    ? { label: `Old ports ${lo} are on`, 上: `Top block (old ${hi} minus ${k} → bottom block)`, 下: `Bottom block (old ${hi} minus ${k} → top block)` }
    : { label: `原 ${lo}口 在`, 上: `上块（原 ${hi}口 减 ${k} 进下块）`, 下: `下块（原 ${hi}口 减 ${k} 进上块）` };
}

function templatePortPlan(device, targetType, config, selectedPorts = new Map()) {
  const refs = templatePortRefs(device, linksOf(device['设备名']));
  const targetPorts = parsePortConfig(config);
  const targetSet = new Set(targetPorts);
  const byPort = new Map();
  for (const ref of refs) for (const atom of new Set(ref.atoms)) {
    if (!byPort.has(atom)) byPort.set(atom, []);
    byPort.get(atom).push(ref);
  }
  const missing = [], choices = [], collisions = [];
  const map = new Map();
  // 24 口并排改成上下两块时，按编号整块对应（默认原 01–12 在上块，可改成下块）
  const split = stackSplitInfo(device['端口配置'], config);
  const splitBank = selectedPorts.get(STACK_SPLIT_KEY) === '下' ? '下' : '上';
  if (split && [...byPort.keys()].some(a => !targetSet.has(a) && stackSplitPort(a, split.k, splitBank))) {
    choices.push({ atom: STACK_SPLIT_KEY, candidates: ['上', '下'], selected: splitBank, stack: split.k });
  }
  for (const [atom, use] of byPort) {
    if (targetSet.has(atom)) {
      map.set(atom, atom);
      continue;
    }
    const stacked = split && stackSplitPort(atom, split.k, splitBank);
    if (stacked) {
      map.set(atom, stacked);
      continue;
    }
    const original = templateSocket(atom, device['类型']);
    const recorded = [...new Set(use.map(r=>r.cable).filter(k=>k!=='other'))];
    const candidates = targetPorts.filter(p => {
      if (lc(p)===lc(atom)) return true;
      const target = templateSocket(p, targetType);
      if (!original || !target || (original.number!==null && original.number!==target.number)) return false;
      if (original.bank && original.bank!==target.bank) return false;
      const media = /\((光|电)\)|^[光电]口/.test(atom.normalize('NFKC'))
        ? original.media : recorded.length===1 ? recorded[0] : original.media;
      return !media || !target.media || media===target.media;
    });
    const picked = selectedPorts.get(atom);
    if (candidates.length===1) map.set(atom,candidates[0]);
    else if (candidates.length>1) {
      choices.push({ atom, candidates });
      if (candidates.includes(picked)) map.set(atom,picked);
    } else missing.push(atom);
  }
  const mappedBack = new Map();
  const limit = targetType==='ODF' ? 2 : 1;
  const oldLimit = device['类型']==='ODF' ? 2 : 1;
  for (const [atom, dest] of map) {
    const duplicate = mappedBack.get(dest);
    if ((duplicate && duplicate!==atom) || (byPort.get(atom).length>limit && (atom!==dest || limit<oldLimit))) collisions.push(dest);
    mappedBack.set(dest,atom);
  }
  const incomplete = missing.length || collisions.length || choices.some(c=>!c.stack&&!map.has(c.atom));
  if (incomplete) return {missing,choices,collisions,ops:[]};
  const ops = [];
  for (const { row, col, raw, atoms } of refs) {
    const next = atoms.map(a=>map.get(a));
    if (next.every((a,i)=>a===atoms[i])) continue;
    const nums = next.map(a=>a.match(/^(\d+)口(.*)$/));
    const value = nums.length===2 && nums.every(Boolean) && nums[0][2]===nums[1][2]
      ? nums.map(m=>m[1]).join('/')+'口'+nums[0][2] : next.join('/');
    if (value!==raw) ops.push(...setCellOps('links',row,col,value));
  }
  if (ops.length && (S.idx.devNameCount.get(lc(device['设备名']))||0)>1) collisions.push(device['设备名']);
  return {missing,choices,collisions,ops:collisions.length?[]:ops};
}

function templatePlanIssue(plan, selectedPorts) {
  if (plan.missing.length) return `${T('模板缺少这些已接线端口')} · ${plan.missing.map(nmEn).join('、')}`;
  if (plan.collisions.length) return `${T('应用后端口会冲突')} · ${[...new Set(plan.collisions)].map(nmEn).join('、')}`;
  if (plan.choices.some(c=>!c.stack&&!c.candidates.includes(selectedPorts.get(c.atom)))) return T('请选择已接线端口的对应位置');
  return '';
}

function templateImportIssue(next) {
  const valid = new Map();
  for (const d of next.sheets.devices.rows) {
    if (!templateOnlyDevice(d['类型'])) continue;
    const t = matchingDeviceTemplate(d['类型'],d['端口配置'],next.templates);
    if (!t) return `${T('设备规格须匹配现有模板')} · ${d['设备名']}`;
    const old = dev(d['设备名']);
    if (old && old['类型']===d['类型'] && templatePortKey(old['端口配置'])===templatePortKey(d['端口配置'])) continue;
    valid.set(lc(d['设备名']),new Set(parsePortConfig(t['端口配置'])));
  }
  for (const l of next.sheets.links.rows) for (const side of ['A','B']) {
    const name = l[side+'端设备'], ports = valid.get(lc(name));
    const invalid = ports && portAtoms(l[side+'端端口']).find(p=>!ports.has(p));
    if (invalid) return `${T('模板缺少这些已接线端口')} · ${name} · ${invalid}`;
  }
  return '';
}

function templateError(t, types) {
  if (templateOnlyDevice(t['类型'])&&!parsePortConfig(t['端口配置']).length) return '请为模板填写端口配置';
  if (!t['名称'] || !t['简称']) return '请填写模板名称和简称';
  if (!types.includes(t['类型'])) return '请选择词库中的设备类型';
  if (t['简称'].includes('/')) return '简称不能包含斜杠';
  return '';
}
function placeRename(row, area, cab) {
  if (row['区域'] === area && str(row['柜号']) === str(cab)) return '';
  const oldPrefix = prefixOf(row['区域']), newPrefix = prefixOf(area);
  if (!oldPrefix || !newPrefix) return '';
  const old = str(row['设备名']), stem = devicePlace(oldPrefix, row['柜号']) + '/';
  const suffix = old.startsWith(stem) ? old.slice(stem.length) : '';
  return suffix && !suffix.includes('/') ? devicePlace(newPrefix, cab) + '/' + suffix : '';
}
function confirmDeviceMove(row, area, cab) {
  const name = placeRename(row, area, cab);
  if (!name || name === row['设备名']) return '';
  if (deviceNameTaken(name, row)) { toast(T('建议名称已存在，设备名保留'), true); return ''; }
  return window.confirm(`${T('同时更新设备名？')}\n${row['设备名']} → ${name}`) ? name : '';
}
function portPreview(target, text) {
  const ports = parsePortConfig(text);
  const labels = ports.map(nmEn);
  target.textContent = `${T('端口预览')} (${ports.length})${ports.length ? ' · ' + labels.join(LANG !== 'zh' ? ', ' : '、') : ''}`;
}
function namedOptions(list, selected, label = str) {
  return list.map(v => `<option value="${esc(v)}"${v === selected ? ' selected' : ''}>${esc(label(v))}</option>`).join('');
}
function deviceRegistrationFields(prefill = {}) {
  const wrap = document.createElement('div');
  wrap.className = 'form device-registration';
  const candidates = existingAreas(), entered = str(prefill['设备名']).trim();
  const rawName = editBack('devices', '设备名', entered, '', {}) || entered;
  const [part, guessedCab, tail] = rawName.split('/');
  const matchedArea = candidates.find(a => part && lc(prefixOf(a)) === lc(part));
  const selectedArea = prefill['区域'] || matchedArea || (candidates.length === 1 ? candidates[0] : '');
  const selectedCab = str(prefill['柜号'] ?? (matchedArea && tail ? guessedCab : ''));
  const suppliedType = str(prefill['类型']), suppliedPorts = str(prefill['端口配置']);
  const matchingTemplate = suppliedType ? S.state.templates.findIndex(t =>
    t['类型'] === suppliedType && templatePortKey(t['端口配置']) === templatePortKey(suppliedPorts)) : -1;
  const field = (id, label, body) => `<label for="drf-${id}">${esc(T(label))}</label>${body}`;
  const extras = editCols('devices').filter(c => !['区域', '柜号', '类型', '设备名', '端口配置'].includes(c));
  wrap.innerHTML =
      field('area', '区域', `<select id="drf-area" data-raw="1"><option value=""></option>${namedOptions(candidates, selectedArea, a => disp('devices', '区域', a))}</select>`)
    + `<div class="help" id="drf-prefix-row" hidden><label>${esc(T('区域前缀'))} <input id="drf-prefix"></label></div>`
    + field('cab', '柜号', '<select id="drf-cab" data-raw="1"></select>')
    + `<div class="help" id="drf-cab-row" hidden><label>${esc(T('新柜号'))} <input id="drf-new-cab"></label></div>`
    + field('template', '设备模板', `<select id="drf-template" data-raw="1"><option value="">${esc(T('选择模板'))}</option>${S.state.templates.map((t, i) => `<option value="${i}"${i === matchingTemplate ? ' selected' : ''}>${esc(templateLabel(t))}</option>`).join('')}</select>`)
    + field('type', '类型', `<select id="drf-type" data-raw="1"><option value=""></option>${namedOptions(S.state.options['设备类型'] || [], matchingTemplate < 0 ? '' : suppliedType, x => disp('devices', '类型', x))}</select>`)
    + field('name', '设备名', `<div class="device-name-fields"><input id="drf-name" value="${esc(disp('devices', '设备名', rawName))}"><button class="btn sm" type="button" id="drf-suggest">${esc(T('使用建议名称'))}</button></div>`)
    + `<div class="help"><label><input type="checkbox" id="drf-ip"${isDeviceIp(rawName) ? ' checked' : ''}> ${esc(T('只有 IP 地址'))}</label></div>`
    + field('ports', '端口配置', `<textarea id="drf-ports" rows="2">${esc(prefill['端口配置'] || '')}</textarea>`)
    + '<div class="help" id="drf-preview" data-raw="1"></div>'
    + extras.map((c, i) => field(`extra-${i}`, c, `<input id="drf-extra-${i}" value="${esc(disp('devices', c, prefill[c] || ''))}">`)).join('')
    + '<div class="help err" id="drf-error" data-raw="1"></div>';
  const el = n => $(`#drf-${n}`, wrap);
  const cabinet = () => el('cab').value === '+new' ? el('new-cab').value.trim() : el('cab').value;
  const prefix = () => prefixOf(el('area').value) || el('prefix').value.trim();
  const template = () => el('template').value === '' ? null : S.state.templates[+el('template').value];
  let suggested = '', custom = !!rawName;
  const refreshCab = selected => {
    const a = el('area').value, cabs = a ? cabinetNames(a) : [];
    const newCab = a && selected && !cabs.includes(selected);
    el('cab').innerHTML = `<option value="">${esc(T('无柜号（现场设备）'))}</option>${namedOptions(cabs, selected, c => disp('devices', '柜号', c))}`
      + (a ? `<option value="+new">${esc(T('＋ 新增柜号'))}</option>` : '');
    if (newCab) { el('cab').value = '+new'; el('new-cab').value = selected; }
    el('cab').disabled = !a;
  };
  const refresh = () => {
    const a = el('area').value, ip = el('ip').checked, t = template();
    el('prefix-row').hidden = !a || !!prefixOf(a) || ip;
    el('cab-row').hidden = el('cab').value !== '+new';
    el('type').disabled = !t || templateOnlyDevice(t['类型']);
    el('ports').disabled = !t;
    el('ports').readOnly = !!t && templateOnlyDevice(el('type').value);
    el('suggest').disabled = ip || !t || !prefix();
    if (!ip && !custom) {
      suggested = suggestDeviceName(a, prefix(), cabinet(), t, el('type').value);
      el('name').value = disp('devices', '设备名', suggested);
    }
    el('name').placeholder = ip ? 'IP' : '';
    portPreview(el('preview'), el('ports').value);
    el('error').textContent = '';
  };
  el('area').onchange = () => { el('prefix').value = ''; el('new-cab').value = ''; refreshCab(''); refresh(); };
  el('cab').onchange = () => { refresh(); if (el('cab').value === '+new') el('new-cab').focus(); };
  el('template').onchange = () => {
    const t = template();
    el('type').value = t ? t['类型'] : '';
    el('ports').value = t ? t['端口配置'] : '';
    refresh();
  };
  el('type').onchange = refresh;
  el('prefix').oninput = el('new-cab').oninput = el('ports').oninput = refresh;
  el('name').oninput = () => { custom = true; refresh(); };
  el('suggest').onclick = () => { custom = false; refresh(); };
  el('ip').onchange = () => {
    if (el('ip').checked && !isDeviceIp(el('name').value.trim())) { el('name').value = ''; custom = false; }
    if (!el('ip').checked) custom = false;
    refresh();
  };
  refreshCab(selectedCab);
  refresh();
  const submit = insertAt => {
    const a = el('area').value, c = cabinet(), p = prefix(), ip = el('ip').checked;
    const typed = el('name').value.trim();
    const raw = ip ? typed : !custom ? suggested : editBack('devices', '设备名', typed, rawName, { '区域': a, '柜号': c });
    const issue = !a ? '请选择区域' : !template() ? '请选择设备模板，缺少的模板请先在词库添加'
      : !el('type').value ? '请选择词库中的设备类型'
      : templateOnlyDevice(el('type').value) && (template()['类型']!==el('type').value
          || templatePortKey(template()['端口配置'])!==templatePortKey(el('ports').value)) ? '设备规格须匹配现有模板'
      : el('cab').value === '+new' && !c ? '请填写新柜号'
      : c.includes('/') ? '柜号不能包含斜杠'
      : ip && !isDeviceIp(raw) ? '请输入有效的 IP 地址'
      : !ip && (!p || p.includes('/')) ? '请填写区域前缀，前缀不能包含斜杠'
      : !raw ? '设备名不能为空' : deviceNameTaken(raw) ? '设备名和已有设备重复' : '';
    if (issue) { el('error').textContent = T(issue); return null; }
    const nr = blankRow('devices'), ops = [];
    Object.assign(nr, { '区域': a, '柜号': c, '类型': el('type').value, '设备名': raw, '端口配置': el('ports').value.trim() });
    extras.forEach((k, i) => { nr[k] = editBack('devices', k, el(`extra-${i}`).value.trim(), prefill[k], nr); });
    if (!ip && !prefixOf(a)) ops.push(deviceMeta('areaPrefix', { ...S.state.areaPrefix, [a]: p }));
    if (c && !cabinetNames(a).includes(c)) ops.push(deviceMeta('cabinets', [...S.state.cabinets, { '区域': a, '柜号': c }]));
    ops.push({ t: 'ins', sheet: 'devices', row: nr, index: insertAt ?? rows('devices').length });
    commit(ops, '新增设备');
    return nr;
  };
  return { wrap, submit };
}
function newDeviceDialog(prefill, insertAt) {
  const form = deviceRegistrationFields(prefill);
  openModal({ title: '新增设备', body: form.wrap, wide: true, buttons: [{ label: '取消' }, {
    label: '添加', primary: true, onClick: () => {
      const r = form.submit(insertAt);
      if (!r) return false;
      if (CUR === 'devices') flashRow('devices', r._id);
    },
  }] });
}
function registerDeviceInline(host, prefill, complete) {
  const form = deviceRegistrationFields({ '设备名': prefill });
  const section = document.createElement('div');
  section.className = 'device-inline';
  section.append(form.wrap);
  const actions = document.createElement('div');
  actions.className = 'btngroup';
  actions.innerHTML = `<button class="btn sm primary" type="button">${esc(T('登记'))}</button><button class="btn sm" type="button">${esc(T('取消'))}</button>`;
  section.append(actions);
  host.replaceChildren(section);
  $('select', form.wrap).focus();
  const [ok, cancel] = actions.children;
  cancel.onclick = () => { host.replaceChildren(); };
  ok.onclick = () => {
    const r = form.submit();
    if (!r) return;
    host.replaceChildren();
    complete(r);
  };
}

/* ---------- area aliases (总图) ---------- */
const DEFAULT_ALIASES = [
  '一车间-磨矿车间 = 磨矿车间, 磨矿, 一车间磨矿, 一车间磨矿车间',
  '一车间-浮选车间 = 浮选车间, 一车间浮选, Flotation',
  '一车间-压滤车间 = 压滤车间, 压滤, 脱水, 脱水车间, 厂前回水, Return Water',
  '一车间-碎矿区域 = 破碎车间, 碎矿区域, 碎矿',
  '一车间-中间矿仓 = 中间矿仓, 中间矿仓(跳线), 中间矿堆',
  '一车间-铜精矿泵房 = 铜精矿泵房, 铜精矿配电室, 铜精矿',
  '二车间-破碎配电室 = 顽石破碎, 二车间破碎, 二车间破碎配电室',
  '二车间-磨矿配电室 = 新磨矿, 二车间磨矿, 二车间磨矿配电室',
  '二车间-浮选配电室 = 新浮选, 二车间浮选, 二车间浮选配电室',
  '二车间-尾矿配电室 = 新尾矿车间, 二车间尾矿, 二车间尾矿配电室, 尾矿配电室',
  '水处理 = Water Treatment',
  '化验楼 = Laboratory',
  '调度中心 = 调度',
].join('\n');
function aliasMap() {
  const m = new Map();
  const txt = S.state.aliases != null ? S.state.aliases : DEFAULT_ALIASES;
  for (const line of txt.split('\n')) {
    const [a, b] = line.split('='); if (!a || !b) continue;
    const area = a.trim(); m.set(lc(area), area); m.set(lc(areaShort(area)), area);
    b.split(/[,，、]/).map(s => s.trim()).filter(Boolean).forEach(s => m.set(lc(s), area));
  }
  return m;
}

/* ---------- glossary: Chinese terms → English / Serbian (used by the page in those languages and by the CAD export) ---------- */
const DEFAULT_GLOSSARY = [
  '一车间 = Workshop 1', '二车间 = Workshop 2',
  '磨矿车间 = Grinding Workshop', '浮选车间 = Flotation Workshop', '压滤车间 = Filter Press Workshop', '碎矿区域 = Crushing Area',
  '中间矿仓 = Intermediate Ore Bin', '铜精矿泵房 = Cu Concentrate Pump House', '破碎配电室 = Crushing Substation', '磨矿配电室 = Grinding Substation',
  '浮选配电室 = Flotation Substation', '尾矿配电室 = Tailings Substation', '破碎车间 = Crushing Workshop',
  '二车间破碎 = WS2 Crushing', '二车间磨矿 = WS2 Grinding', '二车间浮选 = WS2 Flotation', '二车间尾矿 = WS2 Tailings',
  '磨矿 = Grinding', '浮选 = Flotation', '压滤 = Filter Press', '碎矿 = Crushing', '破碎 = Crushing', '铜精矿 = Cu Concentrate', '尾矿 = Tailings', '脱水 = Dewatering',
  '网络柜 = Network Cabinet', '控制站 = Control Station', '顽石破碎 = Pebble Crushing', '机柜 = Cabinet',
  '交换机 = Switch', '光纤收发器 = Fiber Transceiver', '收发器 = Transceiver', '视频光端机 = Video Optical Transceiver', '光端机 = Optical Transceiver',
  '工控机 = Industrial PC', '服务器 = Server', '存储 = Storage', '储存器 = Storage', '监控存储 = CCTV Storage', '摄像头 = Camera', '其他 = Other',
  '光跳线（接头未记录） = Fiber patch cord (connector not recorded)', '光跳线 = Fiber patch cord', '光缆（柜间） = Fiber cable (between cabinets)', '室外光缆 = Outdoor fiber cable',
  '网线（类别未记录） = Ethernet cable (category not recorded)', '网线 = Ethernet cable',
  '未记录 = not recorded', '已核实 = Verified', '待核实 = To verify', '未在用 = Not in use', '已记录 = Recorded', '是 = Yes', '否 = No',
  '区域级（光缆总图） = Area level (fibre master plan)', '配线架级（原表） = Patch panel level (source table)', '配线架级（已核实） = Patch panel level (verified)',
  '配线架级（推断） = Patch panel level (inferred)', '设备级（皮带系统） = Device level (belt system)',
  '操作台 = Console', '操作员站 = Operator Station', '工程师站 = Engineering Station', '中控 = Control Room', '中控室 = Control Room',
  '皮带秤 = Belt Scale', '皮带 = Belt', '球机 = PTZ Camera', '监控大屏 = Video Wall', '监控 = CCTV', '解码器 = Decoder', '配电室 = Substation',
  '高压室 = HV Room', '低压 = LV', '电缆夹层 = Cable Mezzanine', '药剂间 = Reagent Room', '网络箱 = Network Box', '浓密机 = Thickener', '铜硫 = Cu-S',
  '旋流器 = Cyclone', '渣浆 = Slurry', '加球机 = Ball Feeder', '破碎机 = Crusher', '通讯 = Comms', '数采 = Data Acquisition', '水泵房 = Pump House',
  '水处理 = Water Treatment', '化验楼 = Laboratory', '调度中心 = Dispatch Center', '调度 = Dispatch', '车间 = Workshop', '二楼 = 2F', '隔间 = Room', '路 = ch',
  '海康 = Hikvision', '营地 = Camp', '变电站 = Substation', '仓库 = Warehouse', '办公楼 = Office Building', '主井 = Main Shaft', '井 = Shaft',
  // terms used by the table columns shown in English (lists, categories, sources, places)
  '光缆去向不明 = Fibre route unknown', '光缆去向待核实 = Fibre route to verify', '去向不明（？？） = Destination unknown (??)', '收发器电口 = Transceiver electrical port',
  '连线待核实 = Connection to verify', '对端配线架 = Far-end patch panel', '地点确认 = Location to confirm',
  '总览图虚线 = Dashed on overview map', '光缆去向表 / 总览图红色 = Fibre routes sheet / red on overview map', '图上该端口标“？？” = Port marked “??” on drawing',
  '设备清单备注 = Remark in device list', '图上红色，名称后加“？？” = Red on drawing, “??” after the name', '图上写“New Flotation Building？？” = Drawing reads “New Flotation Building??”',
  '图上写“1#柜 5#OFD？？” = Drawing reads “Cab.1 5#OFD??”', '图上写“5#柜 1#OFD？？” = Drawing reads “Cab.5 1#OFD??”', '总览图分开画 = Drawn separately on overview map',
  '11-18 答复：填名称后接？？，之后核查 = 11-18 reply: write the name followed by ??, check later', '11-18 答复：光缆无标签，你就写猜测这样，待核实 = 11-18 reply: cable has no label; write the guess, to verify',
  '11-18 答复：先不填，核对完后再进行猜测 = 11-18 reply: leave blank for now; guess after checking', '11-18 答复：先按分开画 = 11-18 reply: draw separately for now',
  '一车间主表 = Workshop 1 main sheet', '二车间表 = Workshop 2 sheet', '光缆总图 = Fibre master plan', '总体 = overall', '跨配电室链路 = cross-substation links', '皮带系统 = belt system',
  '用户补充 = added by user', '问题清单回答 = issue list answer', '待验证推断 = inferred, to verify',
  '光口 = Optical', '电口 = Electrical', '(上) = (top)', '(下) = (bottom)', '(光) = (optical)', '(电) = (electrical)', '(进) = (in)', '(出) = (out)',
  '自动化 = automation', '合用 = shared', '新拉 = newly laid', '没用了 = no longer used', '没接上 = not connected', '架空 = overhead', '计划 = planned', '芯数未注明 = cores not stated',
  '可能是 = possibly', '可能 = possibly', '推测 = presumed', '现场光缆 = field fibre cable', '现场 = Field', '模块 = Module', '系统 = System', '设备 = Equipment', '网络 = network', '主机 = Host',
  '一号 = No.1', '二号 = No.2', '三号 = No.3', '一楼 = 1F', '地下 = Underground', '地底 = Underground', '地表 = Surface', '至 = to',
  '中间箱 = Junction Box', '接入箱 = Access Box', '转接箱 = Adapter Box', '视屏转接箱 = Video Adapter Box', '箱变 = Box Substation', '熔纤盒 = Splice Box', '跳线 = patch cord',
  '值班室 = Duty Room', '给料 = Feed', '隔膜泵房 = Diaphragm Pump House', '隔膜泵 = Diaphragm Pump', '充填车间 = Backfill Workshop', '充填 = Backfill', '提升机 = Hoist',
  '采矿厂 = Mining Plant', '井口 = Shaft Collar', '工程师 = Engineer', '串口设备联网 = Serial Device Networking', '卸载站信号台 = Unloading Station Signal Post', '驱动站 = Drive Station',
  '高位水池 = High-level Water Tank', '截渗坝 = Seepage Cut-off Dam', '综保 = Protection Relay', '远动柜 = Telecontrol Cabinet', '在线分析仪 = Online Analyser', '石灰乳 = Lime Milk',
  '药剂房 = Reagent House', '药剂 = Reagent', '风机房 = Fan House', '鼓风机 = Blower', '机电车间 = M&E Workshop', '粗矿 = Coarse Ore', '颚破 = Jaw Crusher', '球磨机 = Ball Mill',
  '地磅房 = Weighbridge House', '平台 = Platform', '尾矿库 = Tailings Pond', '锅炉房 = Boiler House', '维修车间 = Repair Workshop', '重机队 = Heavy Equipment Team', '取水泵房 = Water Intake Pump House',
  '中间矿堆 = Intermediate Stockpile', '新浮选厂房 = New Flotation Building', '厂前回水 = return water in front of the plant', '原标注 = originally labelled', '未使用 = Unused', '什么都没接 = nothing connected',
  '浮磨 = Flotation-Grinding', '区域 = Area', '康耐德 = Konnad',
  '监控箱 = CCTV Box', '监控电脑 = CCTV PC', '电脑 = PC', '大屏 = Video Wall', '机房 = Equipment Room', '门卫 = Gatehouse', '通风机 = Ventilation Fan', '停车场 = Car Park',
  '新办公楼 = New Office Building', '宿舍楼 = Dormitory', '食堂 = Canteen', '培训中心 = Training Centre', '活动中心 = Activity Centre', '搅拌站 = Batching Plant', '絮凝剂 = Flocculant',
  '中控台 = Control Desk', '旧系统 = Old System', '大门 = Main Gate', '主线 = main line', '方向 = direction', '中部 = middle', '带驱动站 = Belt Drive Station', '带尾轮 = Belt Tail Pulley',
  '数采上传外网测 = data acquisition uplink (external network side)', '选厂 = Concentrator', '淋浴房 = Shower Room', '下部带 = lower belt', '许继 = XJ', '电力 = power',
  '六大系统 = six major systems', '电力监控 = power monitoring', '尾矿车间 = Tailings Workshop', '皮带 = Belt', '西 = west', '东 = east', '旧 = old', '主副 = main/aux', '皮带驱动站 = Belt Drive Station', '皮带PLC柜 = Belt PLC Cabinet', '带PLC柜 = Belt PLC Cabinet', '带尾轮配电室 = Belt Tail Pulley Substation', '调度楼 = Dispatch Building', '溜井 = Ore Pass', '监控室 = CCTV Room', '压滤机 = Filter Press', '到 = to', '新PLC = new PLC', '电力综保 = Power Protection Relay',
  '绿化车间 = Landscaping Workshop', '硫精矿库 = S Concentrate Store', '新斜坡道 = New Ramp', '膜处理 = Membrane Treatment', '新充填站 = New Backfill Station', '原图写法 = as in the original drawing', '视频 = Video',
].join('\n');
let GLOSS = {};
const glossLang = () => LANG === 'sr' ? 'sr' : 'en';           // language the foreign names are shown in
const GLOSS_KEY = { en: 'glossary', sr: 'glossarySr' };
function glossText(lang = glossLang()) { const v = S.state && S.state[GLOSS_KEY[lang]]; return v != null ? v : lang === 'sr' ? DEFAULT_GLOSSARY_SR : DEFAULT_GLOSSARY; }
function glossary(lang = glossLang()) {
  if (GLOSS[lang]) return GLOSS[lang];
  const m = new Map();
  const txt = glossText(lang);
  for (const line of txt.split('\n')) { const i = line.indexOf('='); if (i < 0) continue; const a = line.slice(0, i).trim(), b = line.slice(i + 1).trim(); if (a && b) m.set(a, b); }
  return (GLOSS[lang] = { map: m, keys: [...m.keys()].sort((a, b) => b.length - a.length) });
}
function resetGlossary() { GLOSS = {}; DT = null; }
const HAS_CJK = /[㐀-鿿豈-﫿]/;
// translate a Chinese name / label; full=false when some Chinese could not be translated
function enName(s, keepPortSuffix, lang = glossLang()) {
  s = str(s); const G = glossary(lang), sr = lang === 'sr';
  if (!HAS_CJK.test(s)) return { text: s, full: true };
  if (G.map.has(s)) return { text: G.map.get(s), full: true };
  const area = s.match(/^(一车间|二车间)-(.+)$/);
  if (area) { const a = enName(area[1], false, lang), b = enName(area[2], false, lang); return { text: a.text + ' - ' + b.text, full: a.full && b.full }; }
  let t = s.replace(/([A-Za-z])(\d+#柜)/g, '$1 $2').replace(/(\d+)#柜\s*/g, sr ? 'Orm.$1 ' : 'Cab.$1 ').replace(/(\d+)号/g, sr ? 'br.$1' : 'No.$1');
  if (!keepPortSuffix) t = t.replace(/(\d+)\/(\d+)口/g, 'P$1/$2').replace(/(\d+)口/g, 'P$1');
  for (const k of G.keys) if (t.includes(k)) t = t.split(k).join(' ' + G.map.get(k) + ' ');
  t = t.replace(/（/g, ' (').replace(/）/g, ') ').replace(/[、，]/g, ', ').replace(/：/g, ': ').replace(/；/g, '; ').replace(/\s+/g, ' ').replace(/\s+([),;:/])/g, '$1').replace(/([(/])\s+/g, '$1').trim();
  return { text: t, full: !HAS_CJK.test(t.replace(/[？]/g, '')) };
}
