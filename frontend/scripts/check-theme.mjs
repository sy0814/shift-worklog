// 颜色和圆角只能用变量（src/theme.css），字号、间距只用规定的几档：写死的颜色在黑暗模式下会看不清，各页大小也会不一致。
// 允许：color: #fff（彩色底上的白字）、半透明黑（阴影、遮罩）、16px 以上的圆角（胶囊）。
// 确实要写死的，在同一行加注释 theme-ok 并说明原因。JS 里的颜色（头像、图表）不查。
import { readdirSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(import.meta.url)
const compiler = (() => { try { return require.resolve('@vue/compiler-sfc') } catch { return require.resolve('vue/compiler-sfc') } })()
const { parse } = require(compiler)
const postcss = createRequire(compiler)('postcss')

const COLOR = /#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b|(?:rgb|hsl)a?\([^)]*\)|(?<![-\w])(?:white|black|red|green|blue|yellow|orange|purple|gr[ae]y|silver|pink|cyan|navy|teal)(?![-\w])/gi
const FONTS = [12, 14, 16, 18, 24] // 32 以上的大数字（考试分数）不限
const GAPS = [0, 2, 4, 8, 12, 16] // 24 以上不限
const COLOR_PROP = /color|background|border|outline|shadow|fill|stroke|^--/

/** 一条声明里不合规矩的值 */
export function problems(prop, value) {
  const bad = []
  if (COLOR_PROP.test(prop)) {
    for (const c of value.replace(/url\([^)]*\)/g, '').match(COLOR) || []) {
      if (prop === 'color' && /^#fff(?:fff)?$/i.test(c)) continue
      if (prop !== 'color' && /^rgba?\(\s*0[\s,]+0[\s,]+0\s*[,/]\s*(?:0?\.\d+|\d{1,2}%)\s*\)$/i.test(c)) continue
      bad.push(c)
    }
  }
  if (/^border(-\w+)*-radius$/.test(prop)) {
    for (const [, n] of value.matchAll(/([\d.]+)px/g)) if (+n > 0 && +n < 16) bad.push(`${n}px（用 --radius / --radius-lg）`)
  }
  if (/^font(-size)?$/.test(prop)) for (const [, n] of value.replace(/\s*\/\s*/g, '/').matchAll(prop === 'font' ? /(?<![\d.\/])(\d[\d.]*)px/g : /([\d.]+)px/g)) if (!FONTS.includes(+n) && +n < 32) bad.push(`${n}px（只用 ${FONTS.join(' / ')}）`)
  if (/^(row-|column-)?gap$/.test(prop)) for (const [, n] of value.matchAll(/([\d.]+)px/g)) if (!GAPS.includes(+n) && +n < 24) bad.push(`${n}px（只用 ${GAPS.join(' / ')}）`)
  return bad
}

export function checkCss(css) {
  const lines = css.split('\n')
  const out = []
  postcss.parse(css).walkDecls((d) => {
    if (lines[d.source.end.line - 1].includes('theme-ok')) return
    for (const c of problems(d.prop, d.value)) out.push({ line: d.source.start.line, text: `${d.prop}: ${c}` })
  })
  return out
}

/** 模板里的 style="…" 和 :style="…" */
export function checkTemplate(html) {
  const out = []
  for (const m of html.matchAll(/(?<![-\w:])(:|v-bind:)?style=(?:"([^"]*)"|'([^']*)')/g)) {
    const line = html.slice(0, m.index).split('\n').length
    const text = m[2] ?? m[3]
    if (m[1]) for (const c of text.match(/#(?:[0-9a-f]{6}|[0-9a-f]{3})\b|(?:borderRadius|border-radius)\W+(?:\d|1[0-5])px/gi) || []) out.push({ line, text: `:style ${c}` })
    if (m[1]) for (const [, p, v] of text.matchAll(/(?<![-\w])(font(?:-?size)?|(?:row-?|column-?)?gap)['"]?\s*:\s*['"`]([^'"`]+)['"`]/gi)) for (const x of problems(/gap/i.test(p) ? 'gap' : /size/i.test(p) ? 'font-size' : 'font', v)) out.push({ line, text: `:style ${p}: ${x}` })
    if (!m[1]) for (const x of checkCss(`a{${text}}`)) out.push({ line, text: x.text })
  }
  return out
}

function* files(dir) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, e.name)
    if (e.isDirectory()) yield* files(path)
    else if (/\.(vue|css)$/.test(e.name) && e.name !== 'theme.css') yield path
  }
}

function selfTest() {
  const n = (css) => checkCss(css).length
  const cases = [
    [n('a{background:white}'), 1], [n('a{color:rgb(0,0,0)}'), 1], [n('a{background:\n#123456}'), 1], [n('a{border-radius:6px}'), 1],
    [n('/* 注释\nbackground: #fff */a{top:0}'), 0], [n('a{background:url(#abc)}'), 0], [n('a{color:#fff;box-shadow:0 1px 2px rgba(0,0,0,.2)}'), 0],
    [n('a{white-space:nowrap;border-radius:18px;border-color:var(--el-border-color-dark)}'), 0], [n('a{background:#fff} /* theme-ok：原因 */'), 0],
    [n('a{background:rgba(0,0,0,1)}'), 1], [n('a{box-shadow:0 0 2px rgb(0 0 0 / 6%)}'), 0],
    [n('a{font-size:13px}'), 1], [n('a{font:13px/1.5 sans-serif}'), 1], [n('a{font:14px/20px sans-serif}'), 0], [n('a{font:14px /  20px sans-serif}'), 0], [checkTemplate(`<i :style="{ rowGap: '6px' }"/>`).length, 1], [n('a{font:600 13px / 20px sans-serif}'), 1],
    [checkTemplate(`<i :style="{ font: '600 13px sans-serif' }"/>`).length, 1], [n('a{gap:6px 12px}'), 1], [n('a{font-size:14px;gap:4px 16px}'), 0],
    [checkTemplate('<el-table :row-style="rowStyle" header-row-style="x"/>').length, 0], [checkTemplate(`<i :style="{ borderRadius: '6px' }"/>`).length, 1],
    [checkTemplate(`<i :style="{ fontSize: '13px', gap: '6px' }"/>`).length, 2],
    [checkTemplate(`<i style='color:#abc' :style="{ color: '#123456' }"/>`).length, 2],
  ]
  cases.forEach(([got, want], i) => { if (got !== want) throw new Error(`检查脚本自测第 ${i + 1} 条不对：${got} ≠ ${want}`) })
}

selfTest()
const bad = []
// WinCC 页面（public/wincc-app）：只查外壳；变量定义、流程图和图例的颜色有含义，不查颜色
const PAPER = /\.stage|svg|::backdrop|\.st\b|\.leg\b|\.pn|\.dot|\.pic|\.colors/ // 图形的 fill / stroke 一律不查
{
  const file = fileURLToPath(new URL('../public/wincc-app/app.css', import.meta.url))
  postcss.parse(readFileSync(file, 'utf8')).walkDecls((d) => {
    const size = /^((row-|column-)?gap|font(-size)?|border(-\w+)*-radius)$/.test(d.prop)
    if (d.parent.type !== 'rule' || (PAPER.test(d.parent.selector) && !(size && !/svg/.test(d.parent.selector))) || /mask|^--|^fill|^stroke/.test(d.prop)) return
    for (const c of problems(d.prop, d.value)) if (!/^#000\w$/.test(c)) bad.push(`public/wincc-app/app.css:${d.source.start.line}  ${d.parent.selector} ${d.prop}: ${c}`)
  })
}
// 两张拓扑图：只查外壳的颜色（尺寸是原程序的，没有归档）。画布是「纸面」；标记色有含义，两种模式一样
const CANVAS = /#drawingCanvas|#movePreview|::backdrop|^header|#modal$|#guideDialog iframe|\.toast-detail/
const MARKED = /\.(pnl-row|pick|cam-|mb-|ck-)|#(multiBox|mbBanner|fzBox|dndTip|camPoolBtn|hostEmpty)|\.host-bar/ // 只有这些地方能用标记色
const MARKS = /^#(ff8c1a|d9364f|9b5de5|ffd23f|ffd27a|8a94a3|1a0f02|10202c|1b2430|0f6b661a)(55|3d|22)?$/i // 选中橙、检查红 / 紫 / 黄、待登记黄、停用灰、标记上的深色字、框选淡绿
for (const app of ['topology-app', 'camera-app']) {
  const file = fileURLToPath(new URL(`../public/${app}/app.css`, import.meta.url))
  postcss.parse(readFileSync(file, 'utf8')).walkDecls((d) => {
    if (d.parent.type !== 'rule' || CANVAS.test(d.parent.selector) || !/^(color|background|border|outline)/.test(d.prop) || /radius/.test(d.prop)) return
    for (const c of problems(d.prop, d.value)) if (!(MARKS.test(c) && MARKED.test(d.parent.selector)) && !(d.prop === 'color' && c === 'white')) bad.push(`public/${app}/app.css:${d.source.start.line}  ${d.parent.selector} ${d.prop}: ${c}`)
  })
}
const src = fileURLToPath(new URL('../src/', import.meta.url))
for (const path of files(src)) {
  const text = readFileSync(path, 'utf8')
  const add = (list, offset) => list.forEach((x) => bad.push(`${relative(process.cwd(), path)}:${x.line + offset}  ${x.text}`))
  if (path.endsWith('.css')) { add(checkCss(text), 0); continue }
  const { descriptor } = parse(text, { filename: path })
  for (const s of descriptor.styles) add(checkCss(s.content), s.loc.start.line - 1)
  if (descriptor.template) add(checkTemplate(descriptor.template.content), descriptor.template.loc.start.line - 1)
}
if (bad.length) {
  console.error(`不合规矩的颜色 / 圆角 / 字号 / 间距 ${bad.length} 处（颜色、圆角用 src/theme.css 里的变量）：\n` + bad.join('\n'))
  process.exit(1)
}
console.log('颜色、圆角、字号、间距检查通过')
