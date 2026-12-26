import dayjs from 'dayjs'

export const fmtTime = (iso) => (iso ? dayjs(iso).format('MM-DD HH:mm') : '')
export const fmtFull = (iso) => (iso ? dayjs(iso).format('YYYY-MM-DD HH:mm') : '')
export const STATUS_TYPE = { not_started: 'info', in_progress: 'warning', done: 'success', handed_over: 'primary', continued: 'info', discarded: 'danger' }
export const isTouch = () => window.matchMedia?.('(pointer: coarse)').matches
export const isNarrow = () => window.innerWidth < 640

// 任务显示哪个班次：不可移交、还没做完、留到后面的班做的显示班组现在的班次（服务器算好的 current_shift）；
// 做完了（含离线点了完成还没同步的）按归属班次
export const shownShift = (task, status = task.status) =>
  (['not_started', 'in_progress'].includes(status) && task.current_shift) || task
