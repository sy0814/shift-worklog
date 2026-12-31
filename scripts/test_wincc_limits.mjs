// 高低限转换工具的测试：node scripts/test_wincc_limits.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import zlib from 'node:zlib';
import vm from 'node:vm';

const html = fs.readFileSync(new URL('./wincc-limits.html', import.meta.url), 'utf8');
assert.match(html, /default-src 'none'/);
const L = new Function(/<script>([\s\S]*)<\/script>/.exec(html)[1] + ';return L')();
const enc = s => new TextEncoder().encode(s).buffer, O = { level: 'first', unit: 's', delay: 5, down: false };
const run = async (buf, o = {}, i = 0) => { const s = (await L.read(buf))[i], g = L.guess(s.rows); return L.convert(s, g.head, g.cols, { ...O, ...o }); };
const brief = r => r.list.map(x => [x.tag, x.lo, x.hi, x.lod, x.hid]);

// 一行一个限值，前面有说明行，几级，延迟带单位
const long = 'Analog alarms\n\nTag\tLimit type\tComparison value\tDelay\tDelay unit\nT1\tUpper limit\t80\t500\tms\nT1\tUpper limit\t90\t2\ts\nT1\tLower limit\t-20,5\t1\tmin\nT2\tEqual\t3\t\t\nT3\tUpper limit\t1,234\t\t\nT4\tLower limit\t0\t\t\n\tUpper limit\t9\t\t\n';
let r = await run(enc(long));
assert.deepEqual(brief(r), [['T1', -20.5, 80, 60, 1], ['T4', 0, '', 5, '']]);
assert.equal(r.bad.length, 3); assert.match(r.list[0].note, /80、90/);
r = await run(enc(long), { level: 'last', down: true });
assert.deepEqual(brief(r), [['T1', -20.5, 90, 60, 2], ['T4', 0, 9, 5, 5]]);

// 一行两个限值，中文、GBK、分号；低不小于高；限值来自变量
r = await run(enc('变量名;下限;上限;间接\nA1;1;2;否\nA2;5;5;\nA3;;7;是\nA4;;;\n'));
assert.deepEqual(brief(r), [['A1', 1, 2, 5, 5]]); assert.deepEqual(r.bad.map(b => b.tag), ['A3', 'A2']);
const utf16 = Buffer.concat([Buffer.from([255, 254]), Buffer.from('变量\t高限\nB\t3\n', 'utf16le')]);
r = await run(new Uint8Array(utf16).buffer); assert.deepEqual(brief(r), [['B', '', 3, '', 5]]);
await assert.rejects(L.read(new Uint8Array([0xd0, 0xcf, 0x11, 0xe0]).buffer), /xlsx/);

// xlsx：两张表，共享文字、内嵌文字、空格子
function zip(files) {
  const a = [], c = []; let at = 0;
  for (const [n, s] of Object.entries(files)) {
    const name = Buffer.from(n), raw = Buffer.from(s), z = zlib.deflateRawSync(raw), h = Buffer.alloc(30), d = Buffer.alloc(46);
    h.writeUInt32LE(0x04034b50, 0); h.writeUInt16LE(8, 8); h.writeUInt32LE(z.length, 18); h.writeUInt32LE(raw.length, 22); h.writeUInt16LE(name.length, 26);
    d.writeUInt32LE(0x02014b50, 0); d.writeUInt16LE(8, 10); d.writeUInt32LE(z.length, 20); d.writeUInt32LE(raw.length, 24); d.writeUInt16LE(name.length, 28); d.writeUInt32LE(at, 42);
    a.push(h, name, z); c.push(d, name); at += 30 + name.length + z.length;
  }
  const dir = Buffer.concat(c), e = Buffer.alloc(22); e.writeUInt32LE(0x06054b50, 0); e.writeUInt16LE(c.length / 2, 8); e.writeUInt16LE(c.length / 2, 10); e.writeUInt32LE(dir.length, 12); e.writeUInt32LE(at, 16);
  return new Uint8Array(Buffer.concat([...a, dir, e])).buffer;
}
const book = zip({
  'xl/workbook.xml': '<workbook><sheets><sheet name="Messages" sheetId="1" r:id="rId1"/><sheet name="Limits &amp; more" sheetId="2" r:id="rId2"/></sheets></workbook>',
  'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Target="/xl/worksheets/sheet2.xml" Id="rId2"/></Relationships>',
  'xl/sharedStrings.xml': '<sst><si><t>Tag</t></si><si><r><t>Upper </t></r><r><t>limit</t></r></si><si><t>P&lt;1</t></si></sst>',
  'xl/worksheets/sheet1.xml': '<worksheet><sheetData><row r="1"><c r="A1"><v>1</v></c></row></sheetData></worksheet>',
  'xl/worksheets/sheet2.xml': '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c><c r="D1" t="inlineStr"><is><t>Lower limit</t></is></c></row><row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" s="1"/><c r="C2"><v>1.234</v></c><c r="D2"><v>-5</v></c></row></sheetData></worksheet>',
});
assert.deepEqual((await L.read(book)).map(s => s.name), ['Messages', 'Limits & more']);
assert.deepEqual(brief(await run(book, {}, 1)), [['P<1', -5, 1.234, 5, 5]]);

// 样本里没有真实名称；公式开头的变量名有保护
const s = (await L.read(enc('Tag\tHigh\tText\nSECRET_PUMP\t5\tsecret note\n')))[0];
assert.doesNotMatch(L.sample(s, 0), /secret/i);

// 真的用系统的导入代码读一遍，每一列都要对上
const app = { h() {}, t: k => k, code: () => 'zh', points: ['T1', '=X', 'ns=1;s=t|SRV::T4'].map((item_id, id) => ({ id, source: 'A', item_id, kind: 'number', name_zh: '', name_sr: '', name_en: '', unit: '', decimals: 1, lo: null, hi: null, lo_delay: 7, hi_delay: 7, alarm: false, active: true })) };
vm.runInNewContext(fs.readFileSync(new URL('../frontend/public/wincc-app/vars.js', import.meta.url), 'utf8'), { APP: app, TextDecoder, Uint8Array });
const out = L.csv([{ tag: 'T1', lo: -20.5, hi: 80, lod: 60, hid: 1 }, { tag: '=X', lo: '', hi: 3, lod: '', hid: 0 }, { tag: 'T4', lo: 0, hi: '', lod: 5, hid: '' }], 'A', true);
const p = app.vars.parse(out), m = app.vars.match(p.rows, p.head, '', false);
assert.deepEqual([...m].map(x => x.state).join().split(','), ['change', 'change', 'change']);
assert.deepEqual(JSON.parse(JSON.stringify(m.map(x => x.patch))), [{ lo: -20.5, hi: 80, lo_delay: 60, hi_delay: 1, alarm: true }, { hi: 3, hi_delay: 0, alarm: true }, { lo: 0, lo_delay: 5, alarm: true }]);
console.log('高低限转换工具：全部通过');
