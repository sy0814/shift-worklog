// 图纸译文：向服务器要 CAD 图上文字的译文（没翻过的排队，隔几秒问一次好了没有）。PDF 的译文是服务器做好的文件，见 DocumentPreview.vue
import api from './api'

const wait = ms => new Promise(done => setTimeout(done, ms))

// alive()：还在看这张图吗。onProgress(已好, 总数)。返回 {answers} / {twin} / {error}
export async function cadTexts(docId, body, items, alive, onProgress) {
  const answers = Array(items.length).fill(null)
  let left = items.map((_, i) => i), first = true
  while (left.length && alive()) {
    const { data } = await api.post(`/equipment/docs/${docId}/texts`,
      { ...body, redo: body.redo && first, first, items: left.map(i => items[i]) }, { timeout: 60000 })
    if (data.twin) return { twin: data.twin }
    if (data.error) return { error: data.error }
    const current = left
    data.results.forEach((answer, n) => { if (answer[0] !== 'pending') answers[current[n]] = answer })
    left = current.filter(i => !answers[i])
    first = false
    onProgress(items.length - left.length, items.length)
    if (left.length) await wait(2500)
  }
  return { answers }
}
