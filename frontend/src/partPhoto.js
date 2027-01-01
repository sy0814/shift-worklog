// AI 识别部件照片：单个编辑窗口（PartPhotoRead.vue）和批量窗口（PartPhotoDialog.vue）共用。
// 只有调用 readPhoto 才会把照片发出去；识别结果只填到页面上，人核对后才保存。
import api, { SLOW } from './api'
import { isBlank, norm } from './spareMatch'

export const MAX_PHOTOS = 20
export const AI_FIELDS = { part: ['model', 'manufacturer', 'technical_parameters'], spare: ['model', 'manufacturer', 'order_number', 'technical_parameters'] }
export const FIELD_LABEL = { name: 'eq.name', model: 'parts.model', manufacturer: 'parts.maker', order_number: 'spare.orderNumber', technical_parameters: 'pai.parameters' }

/** source：{ file } 新照片，或 { savedId } 已经保存的图片 */
export async function readPhoto({ kind, equipmentId, file, savedId, lang, signal }) {
  const data = new FormData()
  data.append('kind', kind)
  data.append('lang', lang)
  if (kind === 'part') data.append('equipment_id', equipmentId)
  if (file) data.append('file', file)
  else data.append('saved_id', savedId)
  return (await api.post('/part-recognition', data, { ...SLOW, silent: true, signal })).data
}

const words = value => String(value ?? '').trim().split(/\s+/).join(' ')
// 技术参数的单位分大小写（mA / MA），不能像型号那样忽略
const same = (field, a, b) => (field === 'technical_parameters' ? words(a) === words(b) : norm(a) === norm(b))
/** 识别出来的和现在填的比：fill = 空着可以补的，differs = 两边不一样的（不自动改） */
export function compare(kind, now, found) {
  const fill = {}, differs = []
  for (const field of AI_FIELDS[kind]) {
    const value = (found[field] || '').trim()
    if (!value) continue
    if (isBlank(now[field])) fill[field] = value
    else if (!same(field, now[field], value)) differs.push({ field, old: now[field], now: value })
  }
  return { fill, differs }
}

/** 型号一样的里面找同一种：厂家也一样的优先；对不准（几个都像）时 match 为空、unsure 为 true，由人选 */
export function pickMatch(list, found) {
  const model = list.filter(x => norm(x.model) && norm(x.model) === norm(found.model))
  const exact = model.filter(x => norm(x.manufacturer) && norm(x.manufacturer) === norm(found.manufacturer))
  const loose = exact.length ? exact : model.filter(x => !norm(x.manufacturer) || !norm(found.manufacturer))
  return loose.length === 1 ? { match: loose[0], unsure: false } : { match: null, unsure: loose.length > 1 }
}
