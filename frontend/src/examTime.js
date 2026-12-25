// 考试的状态颜色、时间显示
import dayjs from 'dayjs'

export const TYPE_ORDER = ['single', 'tf', 'multi', 'blank'] // 试卷里题型的先后，和后端 exam_papers.ORDER 一致
export const byType = (items) => [...items].sort((a, b) => TYPE_ORDER.indexOf(a.type) - TYPE_ORDER.indexOf(b.type))
export const shuffled = (p) => (p.shuffle_questions ? (p.shuffle_options ? 'both' : 'questions') : p.shuffle_options ? 'options' : 'none') // 文案 exam.shuffleFacts
export const PAPER_TAG = { draft: 'info', scheduled: 'warning', open: 'success', closed: 'info' }
export const PERSON_TAG = { assigned: 'info', in_progress: 'warning', submitted: 'success', absent: 'danger', withdrawn: 'info' }
export const range = (a, b) => [a, b].map((x) => (x ? dayjs(x).format('MM-DD HH:mm') : '—')).join(' – ')
export const triText = (v, lang) => v?.[lang] || v?.en || v?.sr || v?.zh || ''
export const clock = (s) => {
  const n = Math.max(0, Math.ceil(s)), h = Math.floor(n / 3600), p = (x) => String(x).padStart(2, '0')
  return (h ? h + ':' : '') + p(Math.floor((n % 3600) / 60)) + ':' + p(n % 60)
}
export const SCORE_TAG = { pass: 'success', fail: 'danger', pending: 'warning' }
export const scoreKey = (s) => (s.passed == null ? 'pending' : s.passed ? 'pass' : 'fail')
