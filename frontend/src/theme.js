// 日间 / 黑暗 / 跟随系统（用户 2026-12-30）。颜色在 theme.css，这里只管 <html> 上有没有 dark 这个 class。
// 选择记在本机浏览器：'theme' = 自己选的。能不能用只看这个页面现在登录的账号（App.vue 里 allowTheme），
// 'theme-on' 只是给下次刷新的提示：index.html 里的小脚本在首次绘制前按它加上 class，免得闪白；别的标签页改了它不算数。
// 各页面逐页核对完之前只给系统管理员试用。
import { reactive } from 'vue'

export const THEMES = ['day', 'dark', 'auto']
const BAR = { day: '#1f2d3d', dark: '#061b24' } // 手机状态栏颜色 = theme.css 的 --bar-bg

const read = (key) => { try { return localStorage.getItem(key) } catch { return null } }
const write = (key, value) => { try { localStorage.setItem(key, value) } catch { /* 存不了就只在这一次有效 */ } }
const system = window.matchMedia?.('(prefers-color-scheme: dark)')

const saved = read('theme')
export const theme = reactive({ mode: THEMES.includes(saved) ? saved : 'day', allowed: read('theme-on') === '1' && !!read('token') })
let printing = false

const isDark = () => !printing && theme.allowed && (theme.mode === 'dark' || (theme.mode === 'auto' && !!system?.matches))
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

export function allowTheme(allowed) {
  theme.allowed = allowed
  write('theme-on', allowed ? '1' : '0')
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
