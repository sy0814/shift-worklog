// 手机上收起下拉框（el-select）。Element 只在「点到别处」时收起，下面几种它不收（用户 2026-12-26）：
//   点表单项的标题：先收起，浏览器又把这一下转给输入框，马上重新打开
//   再点一次能搜索的框：Element 有意不收，只有点右边的小箭头才收
//   手指滑动页面：没有鼠标事件，Element 不知道
// 选项列表里面照常点、照常滑；多选选完一个仍然开着，方便连续选。
const MOVE = 10 // 手指动了这么多像素才算滑动

/** 正开着的下拉框（同一时间只有一个） */
const openInput = () => document.querySelector('.el-select__input[aria-expanded="true"]')

function close(input) {
  // 让 Element 自己按「点到别处」收起；再放掉焦点，手机键盘一起收
  for (const type of ['mousedown', 'mouseup']) document.body.dispatchEvent(new MouseEvent(type, { bubbles: true }))
  input.blur()
  input.closest('.el-select')?.contains(document.activeElement) && document.activeElement.blur()
}

export function installSelectClose() {
  let input = null // 手指按下时正开着的那个
  let from = null
  document.addEventListener('touchstart', (e) => {
    input = e.touches.length === 1 && !e.target.closest?.('.el-select__popper') ? openInput() : null
    from = e.touches[0]
  }, { capture: true, passive: true })

  document.addEventListener('touchmove', (e) => {
    if (!input) return
    const p = e.touches[0]
    if (Math.hypot(p.clientX - from.clientX, p.clientY - from.clientY) < MOVE) return
    close(input)
    input = null
  }, { capture: true, passive: true })

  document.addEventListener('touchcancel', () => { input = null }, { capture: true, passive: true })

  document.addEventListener('click', (e) => {
    const was = input
    input = null
    if (!was?.isConnected) return
    const own = was.closest('.el-select').contains(e.target)
    // 删除一个已选的、清空：照常；已经打了字，点输入框是要改字，不收
    if (own && (e.target.closest('.el-tag__close, .el-select__clear') || (e.target === was && was.value))) return
    if (!own && !(was.id && e.target.closest('label')?.htmlFor === was.id)) return
    e.preventDefault()
    e.stopPropagation()
    close(was)
  }, true)
}
