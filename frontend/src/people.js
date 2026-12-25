// 「人员与排班」（出勤 / 排班 / 员工名册）和「账号与权限」（账号 / 角色权限）两组页面的标签。
// 每个标签是一个子地址（router.js），原来的地址都会转过来。
import { menuHidden, menuName } from './branding'
import { i18n } from './i18n'

// 有一项就能进员工名册（worker.pin：班长只能给成员重设个人密码；exam.scores：只看成绩）
export const ROSTER_PERMS = ['worker.pin', 'worker.manage', 'worker.assign_role', 'worker.account', 'worker.schedule', 'exam.scores']
export const canSeeRoster = (auth) => ROSTER_PERMS.some((p) => auth.can(p))

/** 能看到的标签。出勤、排班可以在「菜单设置」里改名、隐藏；current = 正开着的标签（从链接进来的，隐藏了也显示） */
export function peopleTabs(auth, current) {
  return [
    ...['attendance', 'schedule'].filter((k) => !menuHidden(k) || k === current).map((k) => ({ name: k, label: menuName(k) })),
    ...(canSeeRoster(auth) ? [{ name: 'workers', label: i18n.global.t('nav2.workers') }] : []),
  ]
}
