// 系统名称：管理员在「系统设置」里可改（三种语言，没填的语言用默认名称）；顶部菜单的名称和显示
import { reactive } from 'vue'
import api from './api'
import { i18n } from './i18n'

export const branding = reactive({ zh: '', sr: '', en: '' })

export async function loadBranding() {
  try {
    Object.assign(branding, (await api.get('/branding', { silent: true })).data)
  } catch { /* 断网时用默认名称 */ }
}

/** 当前语言的系统名称 */
export function appTitle(lang = i18n.global.locale.value) {
  return branding[lang] || i18n.global.t('app.title')
}

/** 窗口 / 标签页标题：系统名称是 MICA 时只写全称和口号（跟着界面语言；「MICA」不重复，
 *  旁边的图标和顶栏已经有，用户 2026-12-15） */
export function windowTitle(lang = i18n.global.locale.value) {
  const name = appTitle(lang)
  return /\bMICA\b/i.test(name) ? i18n.global.t('app.tagline', {}, { locale: lang }) : name
}

// ---------------- 顶部菜单：每个车间各自改名、隐藏（用户 2026-12-24，「管理 → 菜单设置」） ----------------
// 键 → 默认名称，和后端 branding.MENUS 一致
export const MENU_NAMES = {
  home: 'nav.home', tasks: 'nav2.tasks', projects: 'proj.title', equipment: 'eq.title', spares: 'spare.title', assistant: 'asst.title',
  topo_menu: 'topo.menu', topology: 'topo.network', camera_topology: 'topo.camera', wincc: 'wincc.menu', people: 'people.title', attendance: 'att.title', schedule: 'nav.schedule', admin: 'menu.admin',
}
const EMPTY = { zh: '', sr: '', en: '', hidden: false }
export const menus = reactive(Object.fromEntries(Object.keys(MENU_NAMES).map((k) => [k, { ...EMPTY }])))

function show(data) {
  for (const k of Object.keys(MENU_NAMES)) Object.assign(menus[k], EMPTY, data?.[k])
}
const cacheKey = (dept) => `menus:${dept || 0}`
/** 服务器返回的本车间菜单：显示并记在本机，下次打开先按它画，菜单不会闪一下再变 */
export function setMenus(data, dept) {
  show(data)
  try { localStorage.setItem(cacheKey(dept), JSON.stringify(data)) } catch { /* 存不了就下次再读 */ }
}
let loading = 0
let reading = null // 正在读 / 读过的那一次
let readingDept
export function loadMenus(dept) {
  readingDept = dept
  return (reading = readMenus(dept))
}
async function readMenus(dept) {
  const mine = ++loading
  let cached = null
  try { cached = JSON.parse(localStorage.getItem(cacheKey(dept))) } catch { /* 坏了就当没有 */ }
  show(cached)
  try {
    const { data } = await api.get('/branding/menu', { silent: true })
    if (mine === loading) setMenus(data, dept) // 期间切换了车间：旧车间的结果不要
  } catch { /* 断网时用上次的 */ }
}
/** 本车间的菜单还没读过就先读（直接打开「人员与排班」的地址时） */
export const ensureMenus = (dept) => (reading && readingDept === dept ? reading : loadMenus(dept))
export const defaultMenuName = (key, lang = i18n.global.locale.value) => i18n.global.t(MENU_NAMES[key], {}, { locale: lang })
/** 菜单在当前语言下的名称：改过用改的，没改用默认 */
export function menuName(key, lang = i18n.global.locale.value) {
  return menus[key][lang] || defaultMenuName(key, lang)
}
/** 本车间把这个菜单隐藏了（只是不显示，不是权限；页面间的链接照样能打开） */
export const menuHidden = (key) => menus[key].hidden
