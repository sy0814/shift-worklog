// CAD 图纸（DXF / DWG）换成译文：图读进来以后、画出来以前，把中文文字换掉（cad.js 调用）。只改浏览器里这一份，原文件不动。
// 译文比中文长：先用旁边的空地方，再压窄，再缩小。文字的真实宽度这时还不知道，按字数估。
import { AcDbBlockReference, AcDbLine, AcDbMLeader, AcDbMText, AcDbPolyline, AcDbTable, AcDbText } from '@mlightcad/data-model'

const CJK = /[㐀-鿿]/
const MAX_SEGMENTS = 60000 // 线条太多的图不逐条看，只避开文字

// 有没有真正的外文单词，和后端 drawing_pdf.has_words 一致
function hasWords(text) {
  const words = text.replace(/\S*\d\S*/g, ' ').match(/[A-Za-zČĆĐŠŽčćđšž]{3,}/g) || []
  return words.some(w => w.length > 3 || w !== w.toUpperCase())
}

const symbols = text => text.replace(/%%c/gi, 'Ø').replace(/%%d/gi, '°').replace(/%%p/gi, '±').replace(/%%[uo]/gi, '')
  .replace(/\\U\+([0-9A-F]{4})/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)))

// 多行文字去掉格式代码，换行变成 \n
export function plainMText(contents) {
  return symbols(contents)
    .replace(/\\\\/g, '\u0001').replace(/\\([{}])/g, (_, c) => (c === '{' ? '\u0002' : '\u0003'))
    .replace(/\\P|\\X|\\N/g, '\n').replace(/\\~/g, ' ')
    .replace(/\\S([^;^#/]*)[\^#/]([^;]*);/g, '$1/$2').replace(/\\[ACcFfHQTWp][^;]*;/g, '').replace(/\\[LlOoKk]/g, '')
    .replace(/[{}]/g, '').replace(/\u0001/g, '\\').replace(/\u0002/g, '{').replace(/\u0003/g, '}')
    .split('\n').map(line => line.trim()).join('\n').trim()
}
const escapeMText = text => text.replace(/\\/g, '\\\\').replace(/[{}]/g, '\\$&').replace(/\n/g, '\\P')

// 估算宽度（字高的倍数）。CAD 的字高是大写字母的高度，换算后汉字约 1.45，字母按 Liberation Sans 的宽度分几档
const CHAR = [[/[ijl'|]/, 0.31], [/[\sIft.,:;/\\]/, 0.4], [/[r()\-"]/, 0.47], [/[mMWw%]/, 1.15], [/[A-ZČĆĐŠŽ&]/, 0.97]]
const measure = text => [...text].reduce((sum, c) => sum + (c > '\u2e80' ? 1.45 : (CHAR.find(([re]) => re.test(c)) || [0, 0.78])[1]), 0)

function slot(entity, text, lines, height, width, x, y, angle, col, row, write) {
  const w = Math.max(...lines.map(measure)) * height * width
  const h = height * (1 + 1.6 * (lines.length - 1))
  const u = x * Math.cos(angle) + y * Math.sin(angle), v = -x * Math.sin(angle) + y * Math.cos(angle)
  const u0 = u - w * col / 2, v0 = v - h * row / 2
  return { entity, text, lines, height, w, angle, col, u0, v0, u1: u0 + w, v1: v0 + h, write }
}

function ofText(e) {
  const text = symbols(e.textString || '').trim()
  if (!text) return null
  const mode = e.horizontalMode || 0, up = e.verticalMode || 0
  const at = mode === 0 && up === 0 ? e.position : e.alignmentPoint
  const col = mode === 1 || mode === 4 ? 1 : mode === 2 ? 2 : 0
  const row = mode === 4 || up === 2 ? 1 : up === 3 ? 2 : 0
  return slot(e, text, [text], e.height, e.widthFactor || 1, at.x, at.y, e.rotation || 0, col, row, (full, short, room) => {
    const at100 = t => measure(t) * e.height * (e.widthFactor || 1)
    const pick = at100(full) * 0.7 <= room ? full : short
    const ratio = Math.min(1, room / at100(pick))
    e.textString = pick
    // 先压窄到七成，还不够再缩小字（最小一半，再挤不下就让它出去，图可以放大看）
    if (ratio < 1) e.widthFactor = (e.widthFactor || 1) * Math.max(0.7, ratio)
    if (ratio < 0.7) scaleText(e, Math.max(0.5, ratio / 0.7))
  })
}
function scaleText(e, k) { e.height *= k }

function ofMText(e) {
  const text = plainMText(e.contents || '')
  if (!text) return null
  const lines = text.split('\n')
  const place = (e.attachmentPoint || 1) - 1
  let angle = e.rotation || 0
  if (!angle && e.direction && (e.direction.x || e.direction.y)) angle = Math.atan2(e.direction.y, e.direction.x)
  // 设了宽度的会自动换行：按换行后的行数算
  const wrap = e.width > 0 ? e.width / e.height : Infinity
  const rows = lines.flatMap(line => Array(Math.max(1, Math.ceil(measure(line) / wrap))).fill(line.slice(0, Math.max(1, Math.floor(wrap / 1.45)))))
  return slot(e, text, rows, e.height, 1, e.location.x, e.location.y, angle, place % 3, 2 - Math.floor(place / 3), (full, short, room) => {
    const size = e.height, box = e.width > 0 ? e.width : Math.min(room, Math.max(...full.split('\n').map(measure)) * size)
    const count = (t, k) => t.split('\n').reduce((n, line) => n + Math.max(1, Math.ceil(measure(line) * size * k / box)), 0) * k
    const allowed = rows.length * 1.25 + 0.01
    let best = [full, 0.55]
    search: for (const t of [full, short]) {
      for (let k = 1; k >= 0.55; k -= 0.05) if (count(t, k) <= allowed) { best = [t, k]; break search }
    }
    e.contents = escapeMText(best[0])
    e.height = size * best[1]
    e.width = box * 1.02
  })
}

function* blocks(db) {
  for (const block of db.tables.blockTable.newIterator()) yield block
}

// 一个块（模型空间、布局、图块）里的文字和线条
function read(block) {
  const slots = [], extra = [], segments = []
  const add = s => { if (s && Number.isFinite(s.u0 + s.v1 + s.w)) slots.push(s) }
  const line = (a, b) => segments.push([Math.min(a.x, b.x), Math.min(a.y, b.y), Math.max(a.x, b.x), Math.max(a.y, b.y)])
  for (const e of block.newIterator()) {
    if (e instanceof AcDbText) add(ofText(e)) // 属性定义也在这里
    else if (e instanceof AcDbMText) add(ofMText(e))
    else if (e instanceof AcDbBlockReference) {
      if (e instanceof AcDbTable) {
        for (let r = 0; r < e.numRows; r++) {
          for (let c = 0; c < e.numColumns; c++) {
            const cell = e.cell(r * e.numColumns + c)
            if (cell?.text) extra.push({ text: plainMText(cell.text), write: (full, short) => { cell.text = escapeMText(short) } })
          }
        }
      } else for (const a of e.attributeIterator()) {
        const s = ofText(a)
        if (s) s.tight = true // 图块自己的线在另一个块里，这里看不到：不往外多占
        add(s)
      }
    } else if (e instanceof AcDbMLeader) {
      const content = e.mtextContent
      if (content?.text) extra.push({ text: plainMText(content.text), write: full => { e.mtextContent = { ...content, text: escapeMText(full) } } })
    } else if (segments.length <= MAX_SEGMENTS) {
      if (e instanceof AcDbLine) line(e.startPoint, e.endPoint)
      else if (e instanceof AcDbPolyline) {
        for (let i = 1; i < e.numberOfVertices; i++) line(e.getPoint2dAt(i - 1), e.getPoint2dAt(i))
        if (e.closed && e.numberOfVertices > 2) line(e.getPoint2dAt(e.numberOfVertices - 1), e.getPoint2dAt(0))
      }
    }
  }
  return { slots, extra, segments: segments.length > MAX_SEGMENTS ? [] : segments }
}

const sameWay = (a, b) => Math.abs(a.angle - b.angle) < 0.01

// 紧挨着的外文（上下两行、左右两处）：给服务器判断是不是已经有译文，和后端 drawing_pdf._beside 一致
function beside(a, b) {
  if (!sameWay(a, b)) return false
  const s = Math.max(a.height, b.height)
  const gapU = Math.max(a.u0, b.u0) - Math.min(a.u1, b.u1), gapV = Math.max(a.v0, b.v0) - Math.min(a.v1, b.v1)
  return (gapU < 0 && gapV < s * 1.2) || (gapV < -s * 0.3 && gapU < s * 3)
}

// 译文能用多宽：到旁边的文字、线条为止，最多原来的四倍
function roomFor(s, slots, segments) {
  const pad = s.height * 0.4, v0 = s.v0 + s.height * 0.1, v1 = s.v1 - s.height * 0.1
  let lo = s.u0 - s.w * 3 - s.height * 8, hi = s.u1 + s.w * 3 + s.height * 8
  const block = (a0, b0, a1, b1) => {
    if (b1 <= v0 || b0 >= v1) return
    if (a0 >= s.u1 - s.height * 0.5) hi = Math.min(hi, a0)
    else if (a1 <= s.u0 + s.height * 0.5) lo = Math.max(lo, a1)
  }
  for (const o of slots) if (o !== s && sameWay(o, s)) block(o.u0, o.v0, o.u1, o.v1)
  const turn = Math.round(s.angle / (Math.PI / 2))
  if (Math.abs(s.angle - turn * Math.PI / 2) < 0.01) {
    const q = ((turn % 4) + 4) % 4
    for (const [x0, y0, x1, y1] of segments) {
      if (q === 0) block(x0, y0, x1, y1)
      else if (q === 1) block(y0, -x1, y1, -x0)
      else if (q === 2) block(-x1, -y1, -x0, -y0)
      else block(-y1, x0, -y0, x1)
    }
  } else { lo = s.u0; hi = s.u1 }
  const left = s.u0 - lo - pad, right = hi - s.u1 - pad
  const more = s.col === 0 ? right : s.col === 2 ? left : 2 * Math.min(left, right)
  return s.w + Math.max(0, s.tight ? Math.min(more, s.w * 0.15) : more)
}

// ask(items)：[[原文, 旁边的外文]] → 同样多的 [状态, 译文, 短译文]。返回 {found 中文几条, replaced, already 已有外文, kept 保留原文}
export async function translateDrawing(db, ask) {
  const parts = [...blocks(db)].map(read)
  const wanted = []
  for (const part of parts) {
    const foreign = part.slots.filter(s => !CJK.test(s.text) && hasWords(s.text))
    for (const s of part.slots) {
      if (CJK.test(s.text)) wanted.push({ s, part, near: foreign.filter(o => beside(s, o)).map(o => o.text.replace(/\n/g, ' ')).join(' | ').slice(0, 300) })
    }
    for (const s of part.extra) if (CJK.test(s.text)) wanted.push({ s, near: '' })
  }
  const usable = wanted.filter(w => w.s.text.length <= 1000)
  const items = [...new Map(usable.map(w => [w.s.text + '\0' + w.near, [w.s.text, w.near]])).values()]
  const info = { found: wanted.length, replaced: 0, already: 0, kept: wanted.length - usable.length }
  if (!items.length) return info
  const answers = await ask(items)
  const table = new Map(items.map(([text, near], i) => [text + '\0' + near, answers[i]]))
  // 先按原文量好每条能用多宽，再一起换
  const todo = usable.map(w => ({ ...w, answer: table.get(w.s.text + '\0' + w.near) }))
  for (const w of todo) if (w.answer?.[0] === 'ok' && w.part) w.room = roomFor(w.s, w.part.slots, w.part.segments)
  for (const { s, answer, room } of todo) {
    if (answer?.[0] === 'ok') { s.write(answer[1], answer[2], room); info.replaced++ }
    else if (answer?.[0] === 'skip') info.already++
    else info.kept++
  }
  return info
}
