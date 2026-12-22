// 循环里每天的写法：day / middle / night / off，或自定义上班时间 "07:00-12:00,14:00-17:00"
export const KINDS = ['day', 'middle', 'night', 'off']
export const isHours = (k) => !!k && !KINDS.includes(k)

/** 时间段 → [[ '07:00', '12:00' ], [ '14:00', '17:00' ]] */
export function splitHours(k) {
  return isHours(k) ? k.split(',').map((p) => p.trim().split('-')) : []
}

/** 时间段 → HoursRanges.vue 编辑用的数组；没有自定义时间时用 fallback */
export const toRanges = (k, fallback = '') => splitHours(isHours(k) ? k : fallback)

/** 反过来拼成字符串；有一格没填返回 ''。结束在半夜一律写 24:00（和后端 check_hours 一样） */
export function joinRanges(ranges) {
  if (!ranges.length || !ranges.every(([a, b]) => a && b)) return ''
  return ranges.map(([a, b]) => `${a}-${b === '00:00' ? '24:00' : b}`).join(',')
}

/** 简短显示：班次用「白 / 中 / 夜 / 休」；时间段用「7-12 14-17」（整点省略分钟） */
export function shortEntry(k, t) {
  if (!isHours(k)) return t('cyc.short.' + k)
  const hm = (s) => (s.endsWith(':00') ? String(Number(s.slice(0, 2))) : s.replace(/^0/, ''))
  return splitHours(k).map(([a, b]) => `${hm(a)}-${hm(b)}`).join(' ')
}

/** 完整显示：07:00–12:00、14:00–17:00 */
export function fullHours(k) {
  return splitHours(k).map(([a, b]) => `${a}–${b}`).join('、')
}

/** 两段之间的休息时间：「07:00-12:00,14:00-17:00」→ [['12:00', '14:00']] */
export function breaks(k) {
  const iv = splitHours(k)
  return iv.slice(1).map(([a], i) => [iv[i][1], a]).filter(([a, b]) => a !== b)
}
