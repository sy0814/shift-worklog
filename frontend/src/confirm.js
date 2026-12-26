// 确认框一律用这个，不直接用 ElMessageBox.confirm（用户 2026-12-26）。
// 用法和 ElMessageBox.confirm 一样；type: 'warning'（删除、扣库存……）或 danger: true 时，
// 光标默认停在「取消」，要确认得先按方向键移过去，免得连按回车误操作（停的位置见 keyboard.js）。
import { ElMessageBox } from 'element-plus'

export function confirmBox(message, title, options) {
  if (title && typeof title === 'object') { options = title; title = undefined }
  const { danger = options?.type === 'warning', customClass = '', ...rest } = options || {}
  return ElMessageBox.confirm(message, title, danger
    ? { ...rest, autofocus: false, customClass: `kb-danger ${customClass}`.trim() } : { ...rest, customClass })
}
