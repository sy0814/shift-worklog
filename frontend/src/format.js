import dayjs from 'dayjs'

export const fmtTime = (iso) => (iso ? dayjs(iso).format('MM-DD HH:mm') : '')
export const fmtFull = (iso) => (iso ? dayjs(iso).format('YYYY-MM-DD HH:mm') : '')
export const STATUS_TYPE = { not_started: 'info', in_progress: 'warning', done: 'success', handed_over: 'primary', continued: 'info', discarded: 'danger' }
export const isTouch = () => window.matchMedia?.('(pointer: coarse)').matches
export const isNarrow = () => window.innerWidth < 640

// 任务显示哪个班次：不可移交、还没做完、留到后面的班做的显示班组现在的班次（服务器算好的 current_shift）；
// 做完了按归属班次。离线点了还没同步的（status = 点的状态，saved = 服务器上的状态）：没开始过的，开始 / 完成时会归到
// 现在的班，照样显示现在的；已经开始过的，完成后仍归原来开始的那个班
export const shownShift = (task, status = task.status, saved = task.status) =>
  ((saved === 'not_started' || (saved === 'in_progress' && status === 'in_progress')) && task.current_shift) || task
