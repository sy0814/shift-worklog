// CAD 图上的文字：交给服务器存起来供搜索（collectTexts），在打开的图里找词并定位（placedTexts）。由 cad.js 调用。
import { CJK, blocks, nearOf, read, translations } from './cadTranslate'
import { findTerms } from './docSearch'

const MAX_PLACED = 100000 // 同一个图块插很多次时，位置不能无限多
const MAX_ITEMS = 50000 // 和服务器一致
const UNIT = [1, 0, 0, 1, 0, 0] // x' = a x + c y + e，y' = b x + d y + f

const times = (m, n) => [m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1], m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
  m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5]]

function boxOf(m, points) {
  const xs = points.map(([x, y]) => m[0] * x + m[2] * y + m[4]), ys = points.map(([x, y]) => m[1] * x + m[3] * y + m[5])
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]
}
function corners(s) { // 沿文字方向的外框 → 图上的四个角
  const c = Math.cos(s.angle), n = Math.sin(s.angle)
  return [[s.u0, s.v0], [s.u1, s.v0], [s.u0, s.v1], [s.u1, s.v1]].map(([u, v]) => [u * c - v * n, u * n + v * c])
}

const seenOn = (s, inner) => !s.unseen && !(inner && s.hidden)
const textOf = s => translations.get(s.key || s.entity) || s.text

// 从各个布局出发，连同里面插入的图块，走到的才是图上看得见的（没用到的图块定义不算）
function walk(db, visit) {
  const parts = new Map()
  const part = block => {
    if (!parts.has(block.objectId)) parts.set(block.objectId, read(block, db))
    return parts.get(block.objectId)
  }
  const go = (block, m, layout, path) => {
    if (!block || path.includes(block.objectId)) return
    const p = part(block)
    if (visit(p, m, layout, path.length > 0) === false) return
    for (const { block: inner, matrix } of p.refs) go(inner, matrix ? times(m, matrix) : m, layout, [...path, block.objectId])
  }
  const known = new Map([...blocks(db)].map(b => [b.objectId, b]))
  for (const l of [...db.objects.layout.newIterator()].sort((a, b) => a.tabOrder - b.tabOrder)) {
    go(known.get(l.blockTableRecordId), UNIT, l.blockTableRecordId, [])
  }
}

// [[文字, 旁边的外文]]，去过重。换成译文之前调用：服务器按这两样找存着的译文
export function collectTexts(db) {
  const seen = new Set(), found = new Map()
  walk(db, (part, m, layout, inner) => {
    if (seen.has(part)) return false // 这个图块（和它里面的）已经收过
    seen.add(part)
    const near = nearOf(part)
    for (const s of [...part.slots, ...part.extra]) {
      if (!s.text || !seenOn(s, inner) || found.size >= MAX_ITEMS) continue
      const text = s.text.slice(0, 20000), beside = CJK.test(text) && s.lines ? near(s) : ''
      found.set(text + '\0' + beside, [text, beside])
    }
  })
  return [...found.values()]
}

// 图上每一处文字：{text, layout, box: [x0, y0, x1, y1]}
export function placedTexts(db) {
  const out = []
  walk(db, (part, m, layout, inner) => {
    if (out.length >= MAX_PLACED) return false
    for (const s of part.slots) if (seenOn(s, inner)) out.push({ text: textOf(s), layout, box: boxOf(m, corners(s)) })
    for (const s of part.extra) {
      try {
        let points = s.corners
        if (!points) {
          const { min, max } = s.entity.geometricExtents
          points = [[min.x, min.y], [max.x, min.y], [min.x, max.y], [max.x, max.y]]
        }
        out.push({ text: textOf(s), layout, box: boxOf(m, points) })
      } catch { /* 算不出位置的不能定位 */ }
    }
  })
  return out.filter(p => p.box.every(Number.isFinite))
}

// 几个词都在的那条文字最准；没有的话（词分散在图上各处）每个词的位置都列出来
export function matchTexts(placed, terms) {
  if (!terms.length) return []
  const whole = placed.filter(p => terms.every(term => findTerms(p.text, [term]).length))
  if (whole.length || terms.length < 2) return whole
  const parts = terms.map(term => placed.filter(p => findTerms(p.text, [term]).length))
  if (parts.some(p => !p.length)) return [] // 有一个词图上没有：和资料列表的搜索一样，不算找到
  const any = new Set(parts.flat())
  return placed.filter(p => any.has(p))
}
