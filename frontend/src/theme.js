// 日间 / 黑暗 / 跟随系统（用户 2026-12-30）。颜色在 theme.css，这里只管 <html> 上有没有 dark 这个 class。
// 选择记在本机浏览器（localStorage 的 'theme'），不跟账号走。首次绘制前由 index.html 里的小脚本先加上 class，免得刷新时闪白。
// 三个独立页面（WinCC、两张拓扑图）自己读同一个值，见 public/wincc-app/theme-frame.js。
import { reactive } from 'vue'

export const THEMES = ['day', 'dark', 'auto']
const BAR = { day: '#1f2d3d', dark: '#061b24' } // 手机状态栏颜色 = theme.css 的 --bar-bg

const read = (key) => { try { return localStorage.getItem(key) } catch { return null } }
const write = (key, value) => { try { localStorage.setItem(key, value) } catch { /* 存不了就只在这一次有效 */ } }
const system = window.matchMedia?.('(prefers-color-scheme: dark)')

const saved = read('theme')
export const theme = reactive({ mode: THEMES.includes(saved) ? saved : 'day' })
let printing = false

const isDark = () => !printing && (theme.mode === 'dark' || (theme.mode === 'auto' && !!system?.matches))
function paint() {
  const dark = isDark()
  document.documentElement.classList.toggle('dark', dark)
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark ? BAR.dark : BAR.day)
}

export function setTheme(mode) {
  if (!THEMES.includes(mode)) return
  theme.mode = mode
  write('theme', mode)
  paint()
}

export function installTheme() {
  paint()
  system?.addEventListener?.('change', () => paint())
  // 打印永远用日间的颜色：深底又费墨又看不清
  window.addEventListener('beforeprint', () => { printing = true; paint() })
  window.addEventListener('afterprint', () => { printing = false; paint() })
  // 别的标签页改了，这边跟着变
  window.addEventListener('storage', (e) => {
    if (e.key !== 'theme' || !THEMES.includes(e.newValue)) return
    theme.mode = e.newValue
    paint()
  })
}
