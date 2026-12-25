// 设备资料搜索的标黄：和后端一样比对——不分大小写、不分塞语音标（lezaj = ležaj）、不分连字符的几种写法、不管汉字之间的空格和换行
const CJK = /[㐀-鿿]/

function fold(text) {
  let out = ''
  const at = [] // out 里每个字在原文里的位置
  for (let i = 0; i < text.length; i++) {
    if (/\s/.test(text[i])) {
      let end = i
      while (end + 1 < text.length && /\s/.test(text[end + 1])) end++
      if (!(CJK.test(text[i - 1] || '') && CJK.test(text[end + 1] || ''))) { out += ' '; at.push(i) }
      i = end
      continue
    }
    for (const c of text[i].normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/đ/g, 'd').replace(/[\u00ad\u2010-\u2015\u2212]/g, '-')) { out += c; at.push(i) }
  }
  return { out, at }
}

export const termsOf = query => [...new Set((query || '').split(/\s+/).filter(Boolean).map(word => fold(word).out))].filter(Boolean)

// 命中的位置 [[开始, 结束)]，按先后排，重叠的合并
export function findTerms(text, terms) {
  const { out, at } = fold(text)
  const found = []
  for (const term of terms) {
    for (let i = out.indexOf(term); i >= 0; i = out.indexOf(term, i + term.length)) found.push([at[i], at[i + term.length - 1] + 1])
  }
  found.sort((a, b) => a[0] - b[0])
  const merged = []
  for (const [from, to] of found) {
    const last = merged[merged.length - 1]
    if (last && from <= last[1]) last[1] = Math.max(last[1], to)
    else merged.push([from, to])
  }
  return merged
}

// 切成 [{ text, hit }]，页面上逐段显示（不拼 HTML）
export function splitHits(text, terms) {
  const parts = []
  let done = 0
  for (const [from, to] of findTerms(text, terms)) {
    if (from > done) parts.push({ text: text.slice(done, from), hit: false })
    parts.push({ text: text.slice(from, to), hit: true })
    done = to
  }
  if (done < text.length) parts.push({ text: text.slice(done), hit: false })
  return parts
}
