// 系统名称：管理员在「系统设置」里可改（三种语言，没填的语言用默认名称）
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

// ---------------- 菜单名称（用户 2026-12-22：系统设置里能改） ----------------
// 键 → 默认名称，和后端 branding.MENUS 一致
export const MENU_NAMES = { topo_menu: 'topo.menu', topology: 'topo.network', camera_topology: 'topo.camera' }
export const menuNames = reactive(Object.fromEntries(Object.keys(MENU_NAMES).map((k) => [k, { zh: '', sr: '', en: '' }])))

export function setMenuNames(data) {
  for (const k of Object.keys(MENU_NAMES)) Object.assign(menuNames[k], data[k])
}
export async function loadMenuNames() {
  try {
    setMenuNames((await api.get('/branding/menu', { silent: true })).data)
  } catch { /* 断网时用默认名称 */ }
}
export const defaultMenuName = (key, lang) => i18n.global.t(MENU_NAMES[key], {}, { locale: lang })
/** 菜单在当前语言下的名称：改过用改的，没改用默认 */
export function menuName(key, lang = i18n.global.locale.value) {
  return menuNames[key][lang] || defaultMenuName(key, lang)
}
