"""角色权限：所有「谁能做什么」的判断都在这里。

每个角色（roles 表）有一张权限表 {权限: 范围}：
  none = 不能；self = 只限自己（自己是带队人 / 参与人员的任务、自己传的照片）；
  team = 本班组（含当天和本班组合并显示的班组，例如常白班 ↔ 白班主班组）；dept = 本车间的所有班组；
  plant = 本厂所有单位；all = 全公司。
独立管理员账号不看员工角色。公司业务管理拥有全部业务权限，系统运维单独核对。
名册里没有设角色的人按「成员」角色算。
"""

from dataclasses import dataclass, field

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Department, Plant, Role, Task, User, Worker, Workshop
from .shifts import Schedule

SCOPES = ("none", "self", "team", "dept", "plant", "all")
RANK = {s: i for i, s in enumerate(SCOPES)}

# 页面分组、顺序和合法范围共用同一份定义。
GROUPS = {
    "task": {
        "task.view": ("team", "dept", "plant", "all"),  # 看任务（任务列表、交接班、警示）
        "task.create": ("none", "team", "dept", "plant", "all"),  # 新建任务
        "task.edit": ("none", "self", "team", "dept", "plant", "all"),  # 改内容、带队人、参与人员、时间
        "task.status": ("none", "self", "team", "dept", "plant", "all"),  # 开始 / 完成
        "task.handover": ("none", "team", "dept", "plant", "all"),  # 移交
        "task.discard": ("none", "team", "dept", "plant", "all"),  # 废弃
        "task.edit_done": ("none", "team", "dept", "plant", "all"),  # 改已完成的任务（含重新打开）
        "experience.confirm": ("none", "team", "dept", "plant", "all"),  # 确认维修经验卡
        "photo.upload": ("none", "self", "team", "dept", "plant", "all"),  # 传照片
        "photo.delete": ("none", "self", "team", "dept", "plant", "all"),  # 删照片（self = 只删自己传的）
        "translation.correct": ("none", "team", "dept", "plant", "all"),  # 校对译文
        "export": ("none", "team", "dept", "plant", "all"),  # 导出 Excel
    },
    "project": {
        "project.manage": ("none", "team", "dept", "plant", "all"),  # 建项目、加子项目、改派（team = 子项目只能分给本班组和合并的班组）
        "planning.manage": ("none", "dept", "plant", "all"),  # 管理检修安排
        "inspection.manage": ("none", "team", "dept", "plant", "all"),  # 定期巡查项（team = 固定派给本班组的）
    },
    "equipment": {
        "equipment.view": ("none", "plant", "all"),
        "equipment.manage": ("none", "dept", "plant", "all"),  # 新增、修改设备及部件
        "equipment.import": ("none", "dept", "plant", "all"),  # Excel 导入设备
        "equipment.export": ("none", "dept", "plant", "all"),  # 设备台账、设备统计 Excel
        "equipment.retire": ("none", "dept", "plant", "all"),  # 启用、停用、删除设备
        "equipment.docs_upload": ("none", "dept", "plant", "all"),  # 上传设备资料
        "equipment.docs_download": ("none", "dept", "plant", "all"),  # 下载设备资料和译文
        "equipment.docs_delete": ("none", "dept", "plant", "all"),  # 删除设备资料
        "ai.import": ("none", "dept", "plant", "all"),  # AI 识别导入设备资料（含 OCR）
    },
    "spare": {
        "spare.view": ("none", "dept", "plant", "all"),  # 查看备件和库存
        "spare.request": ("none", "self", "team", "dept", "plant", "all"),  # 申请领用备件
        "spare.manage": ("none", "dept", "plant", "all"),  # 管理备件资料和异常
        "spare.receive": ("none", "dept", "plant", "all"),  # 入库、期初、调拨
        "spare.issue": ("none", "dept", "plant", "all"),  # 确认领用、退回、取消他人申请
        "spare.adjust": ("none", "dept", "plant", "all"),  # 盘点、冲销库存流水
        "spare.import": ("none", "dept", "plant", "all"),  # 导入备件 Excel
        "spare.export": ("none", "dept", "plant", "all"),  # 导出备件 Excel
    },
    "attendance": {
        "attendance.edit": ("none", "team", "dept", "plant", "all"),  # 改出勤、两人换班、批量安排
        "overtime.edit": ("none", "team", "dept", "plant", "all"),  # 设置加班
        "schedule.team_shift": ("none", "team", "dept", "plant", "all"),  # 班组调班（整个班组改班 / 两个班组互换）
        "schedule.why": ("none", "team", "dept", "plant", "all"),  # 看排班原因（「为什么？」：某人 / 某班组某天的班是怎么来的）
    },
    "people": {
        "worker.manage": ("none", "dept", "plant", "all"),  # 名册资料、导入导出
        "worker.assign_role": ("none", "dept", "plant", "all"),  # 分配员工角色
        "worker.account": ("none", "dept", "plant", "all"),  # 管理员工个人账号
        "worker.schedule": ("none", "dept", "plant", "all"),  # 维护员工个人长期排班
        "worker.avatar": ("none", "team", "dept", "plant", "all"),  # 改员工头像
        "worker.pin": ("none", "team", "dept", "plant", "all"),  # 重设成员的个人密码
        "team.manage": ("none", "dept", "plant", "all"),  # 班组管理：新增 / 修改 / 删除班组
        "menu.manage": ("none", "dept", "plant", "all"),  # 菜单设置：本车间顶部菜单改名、隐藏 / 显示
        # 班组权限下放（用户 2026-12-30）：增删改本班组专用的角色，给出的权限不能超过自己的
        "role.manage": ("none", "dept"),
    },
    "exam": {"exam.manage": ("none", "dept", "plant", "all"), "exam.assign": ("none", "dept", "plant", "all"),
             "exam.grade": ("none", "dept", "plant", "all"),
             "exam.scores": ("none", "team", "dept")},  # 在员工名册里看考试成绩（只有分数；有它照样能参加考试）
    "ai": {
        "ai.ask": ("none", "dept", "plant", "all"),  # AI 问答（查到的数据仍按「看任务」等权限过滤）
        "analysis": ("none", "dept", "plant", "all"),  # AI 工作量分析
        "api.use": ("none", "dept", "plant", "all"),  # 外部只读接口，仍须核对各项业务权限
    },
    "topology": {
        "topology.view": ("none", "plant", "all"),  # 网络拓扑图：看
        "topology.edit": ("none", "plant", "all"),  # 网络拓扑图：修改
        "camera.view": ("none", "plant", "all"),  # 监控视频拓扑图：看
        "camera.edit": ("none", "plant", "all"),  # 监控视频拓扑图：修改
        "topology.export": ("none", "plant", "all"),  # 网络、监控两张图共用
        "topology.import": ("none", "plant", "all"),
    },
    "overview": {"overview.view": ("none", "plant", "all")},  # 看本厂或全公司的运营数字
    "wincc": {  # WinCC 相关的权限都放这一组（用户 2026-12-27）
        "wincc.view": ("none", "plant", "all"),  # WinCC 监控：看
        "wincc.edit": ("none", "plant", "all"),  # WinCC 监控：改点名、画面、报表
        "wincc.export": ("none", "plant", "all"),
        "wincc.import": ("none", "plant", "all"),
        "wincc.link": ("none", "plant", "all"),  # 给设备关联测点（还要能管那台设备）
        "wincc.snapshot": ("none", "plant", "all"),  # 还要能看任务
        "wincc.snapshot_edit": ("none", "plant", "all"),  # 还要能改任务
    },
}
PERMS = {key: scopes for group in GROUPS.values() for key, scopes in group.items()}

# 不扩大单位切换范围，也不因代管别的单位而获得这些权限。
NO_DEPT = {*GROUPS["wincc"], *GROUPS["topology"], "overview.view", "api.use"}

TRANSFER_PERMS = {"equipment.export", "equipment.docs_download", "topology.export", "topology.import",
                  "wincc.export", "wincc.import"}


def elevated_plant(perms: dict | None) -> set[str]:
    """成员默认的本厂设备查看不影响分角色、账号和下级管理员的权限上限。"""
    return {k for k, v in (perms or {}).items() if v == "plant" and k != "equipment.view"}


def within(who: "Who", perms: dict | None) -> bool:
    """这张权限表有没有超过这个人自己的权限（下级管理员分权限不能超过自己的）。
    内置成员人人都有的那几项（MEMBER_PERMS，例如看拓扑图）自己没有也能给。"""
    if not who.is_company_admin and elevated_plant(perms):
        return False
    return all(RANK[v] <= max(RANK[who.scope(k)], RANK[MEMBER_PERMS[k]])
               for k, v in normalize(perms or {}).items() if v != "none")


def controls(db: Session, who: "Who", role: "Role | None") -> bool:
    """能不能管这个角色的人的账号（重设密码等于能用他的身份登录）：角色的权限不能超过自己的。
    「成员」和现在成员也有的权限不算超过，否则只管账号的人连普通成员都管不了。"""
    if who.is_company_admin or role is None:
        return True
    plant = elevated_plant(role.permissions)
    if role.code == "member" and not plant:
        return True
    member = normalize(db.scalar(select(Role.permissions).where(Role.code == "member")) or {})
    return all(RANK[v] <= RANK[who.scope(k)] or (k not in plant and RANK[v] <= RANK[member[k]])
               for k, v in normalize(role.permissions or {}).items())


def wide_rank(perms: dict | None, ignore: set[str] = NO_DEPT) -> int:
    """跨单位权限的上限。"""
    plant = elevated_plant(perms)
    return max((RANK[v] for k, v in (perms or {}).items()
                if (v == "all" or k in plant) and k != "api.use" and k not in ignore), default=0)


def factory_wide(perms: dict | None, ignore: set[str] = NO_DEPT) -> bool:
    return bool(wide_rank(perms, ignore))


LEADER_PERMS = {
    "equipment.view": "plant",
    **dict.fromkeys(TRANSFER_PERMS, "none"),
    "wincc.view": "none", "wincc.edit": "none", "wincc.link": "none",
    "wincc.snapshot": "none", "wincc.snapshot_edit": "none",
    "exam.manage": "none", "exam.assign": "none", "exam.grade": "none", "exam.scores": "none",
    "spare.view": "dept", "spare.request": "team", "spare.manage": "none", "spare.receive": "none", "spare.issue": "none", "spare.adjust": "none", "spare.import": "none", "spare.export": "none",
    "task.view": "dept", "task.create": "team", "task.edit": "team", "task.status": "team",
    "task.handover": "team", "task.discard": "team", "task.edit_done": "none",
    "experience.confirm": "team",
    "photo.upload": "team", "photo.delete": "team", "translation.correct": "team",
    "attendance.edit": "team", "overtime.edit": "team", "schedule.team_shift": "team", "schedule.why": "dept",
    "inspection.manage": "team", "export": "team", "worker.avatar": "team", "worker.pin": "team",
    "project.manage": "team", "equipment.manage": "dept", "equipment.docs_upload": "dept",
    "equipment.docs_delete": "dept", "equipment.import": "dept", "equipment.retire": "dept",
    "planning.manage": "none", "worker.assign_role": "none", "worker.account": "none", "worker.schedule": "none", "worker.manage": "none", "team.manage": "none", "menu.manage": "none", "role.manage": "none",
    "analysis": "none", "ai.ask": "dept", "ai.import": "none", "api.use": "none",
    "topology.view": "all", "topology.edit": "none", "camera.view": "all", "camera.edit": "none",
    "overview.view": "none",
}
MEMBER_PERMS = {k: ("team" if k == "task.view" else "self" if k in ("task.status", "photo.upload", "photo.delete")
                    else "none") for k in PERMS}

MEMBER_PERMS.update({"equipment.view": "plant", "spare.view": "dept", "spare.request": "self", "topology.view": "all", "camera.view": "all"})

# 车间管理员：本车间里什么都能做（相当于本车间的管理员）
DEPT_ADMIN_PERMS = {k: ("dept" if "dept" in v else "none") for k, v in PERMS.items()}

DEPT_ADMIN_PERMS["equipment.view"] = "plant"
DEPT_ADMIN_PERMS.update(dict.fromkeys(TRANSFER_PERMS, "none"))  # 导入导出、资料下载须单独授权
DEPT_ADMIN_PERMS["overview.view"] = "none"  # 看运营总览须单独授权
DEPT_ADMIN_PERMS["ai.import"] = "none"  # 允许外部识别须单独授权
DEPT_ADMIN_PERMS["api.use"] = "none"  # 外部接口须单独授权
DEPT_ADMIN_PERMS["topology.view"] = DEPT_ADMIN_PERMS["camera.view"] = "all"  # 修改拓扑图须单独授权

# 内置角色：班长、副班长、成员、车间管理员（「其他电工」0062 起是普通自定义角色，不再自动补）
BUILTIN_ROLES = [
    # code, zh, sr, en, 权限, 登录方式, 首页单独显示
    ("leader", "班长", "Šef smene", "Shift leader", LEADER_PERMS, "password", True),
    ("deputy", "副班长", "Zamenik šefa", "Deputy leader", LEADER_PERMS, "password", True),
    ("member", "成员", "Član ekipe", "Team member", MEMBER_PERMS, "pin", False),
    ("dept_admin", "班组管理员", "Upravnik grupe", "Team group manager", DEPT_ADMIN_PERMS, "password", False),
]


def normalize(perms: dict) -> dict:
    """补齐缺的权限（按最小范围），去掉不认识的、范围不合法的。"""
    out = {}
    for k, allowed in PERMS.items():
        v = perms.get(k, "plant" if k == "equipment.view" else None)
        out[k] = v if v in allowed else allowed[0]
    return out


@dataclass
class Who:
    """当前用户的权限上下文（一次请求里算一次）。"""

    user: User
    perms: dict[str, str]  # 管理员为空 dict
    worker_id: int | None
    group: set[int] | None  # 本班组 + 合并显示的班组；管理员为 None
    dept_id: int | None = None  # 自己的车间；系统管理员为 None
    dept_teams: set[int] = field(default_factory=set)  # 本车间的所有班组
    sched: Schedule | None = None  # 供同一次请求里的派工、人员状态等复用
    own_perms: dict[str, str] | None = None  # 以管理员身份在别的班组时：自己角色原来的权限
    home_plant: int | None = None
    plant_depts: set[int] = field(default_factory=set)
    plant_teams: set[int] = field(default_factory=set)
    acting_plant: int | None = None  # 仅当前请求实际进入的代管单位，不扩大本人的 plant 权限
    on_loan: bool = False  # 当前按跨厂协作单出勤。旧的手工顶班权限不变。

    @property
    def company_direct(self) -> bool:
        """公司直属人员没有所属厂。仅设备查看与人员名单沿用原有的公司范围。"""
        return self.worker_id is not None and self.home_plant is None

    @property
    def equipment_plants(self) -> set[int]:
        return {self.home_plant, self.acting_plant} - {None}

    @property
    def my_team(self) -> int | None:
        """没指定班组时默认记到的「自己班组」。以管理员身份在别的班组时没有，免得借这个身份往自己班组里写。"""
        return None if self.own_perms is not None else self.user.team_id

    @property
    def is_company_admin(self) -> bool:
        return self.user.is_company_admin

    @property
    def is_ops(self) -> bool:
        return self.user.is_ops

    def scope(self, perm: str) -> str:
        s = "all" if self.is_company_admin else self.perms.get(perm, "none")
        if s == "plant" and self.home_plant is None:
            # 保留配置值，不把查看例外变成可以转授的 all。
            return s if perm == "equipment.view" and self.company_direct else "none"
        return s

    def has(self, perm: str) -> bool:
        return self.scope(perm) != "none"

    def plant_ok(self, perm: str, plant_id: int | None) -> bool:
        """按厂授权只看本人所属厂，不能因代管单位或借调而扩大。"""
        scope = self.scope(perm)
        return scope == "all" or (scope == "plant" and plant_id is not None and plant_id == self.home_plant)

    def teams_in(self, perm: str) -> set[int] | None:
        """这个权限能管哪些班组：None = 全部；空集 = 没有。"""
        s = self.scope(perm)
        if s == "all":
            return None
        group = self.group or set()
        # 借调人员能做当班任务，不把原厂的名册、出勤、导出等权限带到用人厂。
        if self.on_loan and not perm.startswith(("task.", "photo.")) and perm != "translation.correct":
            group = group & self.plant_teams
        if s in ("dept", "plant"):
            teams = self.plant_teams if s == "plant" else self.dept_teams
            return teams | group
        if s == "team":
            return set(group)
        return set()

    def team_ok(self, perm: str, team_id: int | None) -> bool:
        """不涉及「自己」的权限：能不能对这个班组做。"""
        ids = self.teams_in(perm)
        return ids is None or (team_id is not None and team_id in ids)

    def dept_ok(self, perm: str, dept_id: int | None) -> bool:
        """按车间的权限（班组管理、名册、AI 分析……）：能不能管这个车间。"""
        s = self.scope(perm)
        if s == "plant":
            return dept_id in self.plant_depts
        return s == "all" or (s == "dept" and dept_id is not None and dept_id == self.dept_id)

    def task_ok(self, perm: str, task: Task) -> bool:
        """对这条任务能不能做 perm。"""
        s = self.scope(perm)
        if s == "none":
            return False
        ids = self.teams_in(perm)
        if ids is not None and task.team_id not in ids and self.own_perms is not None \
                and self.own_perms.get(perm, "none") == "none":
            return False  # 管理员身份只管所看的班组，不能借它操作别处自己参与的任务
        if ids is None or task.team_id in ids:
            return True
        if self.worker_id is not None:
            return self.worker_id == task.lead_worker_id or any(w.id == self.worker_id for w in task.workers)
        return False

    @property
    def plant_view(self) -> bool:
        """本人当前按本厂档看任务，包括没有所属厂的情况。"""
        return self.perms.get("task.view") == "plant"

    def visible_team_ids(self) -> set[int] | None:
        """能看到哪些班组的任务。None = 全部。"""
        return self.teams_in("task.view")


def role_of(db: Session, worker: Worker | None) -> Role | None:
    if worker is None:
        return None
    if worker.role_id:
        r = db.get(Role, worker.role_id)
        if r is not None and (r.plant_id is None or r.plant_id == plant_of(
                db, worker.department_id, worker.workshop_id, worker.plant_id)):
            return r
    return db.scalar(select(Role).where(Role.code == "member"))


def account_mode(db: Session, worker: Worker | None) -> str:
    """这个人怎么登录：password / pin。公司、厂部、车间直属人员没有班组可点，一律用个人账号。"""
    if worker is not None and worker.team_id is None and worker.department_id is None:
        return "password"
    role = role_of(db, worker)
    return role.login_mode if role else "pin"


def group_ids(db: Session, team_id: int | None, sched: Schedule | None = None) -> set[int]:
    """本班组 + 合并显示的班组：今天它上的那个班、首页交接班正在显示的那个班（当前或下一个）；
    昨天上夜班的话，凌晨也算昨天夜班合并的。"""
    from .schedule_service import load_schedule, local_now

    if team_id is None:
        return set()
    sched = sched or load_schedule(db)
    team = sched.team(team_id)
    if team is None:
        return {team_id}
    now = local_now()
    today = now.date()
    out = {team_id} | {t.id for t in sched.paired_teams(team, today)}
    # 首页交接班显示的是它当前在上的班；不在班就是它的下一个班（例如常白班 15:00 下班后显示明天和它合并的班组）
    d, k = sched.for_dept(team.dept).shift_at(now)
    try:
        sd, sk = (d, k) if sched.is_on(team, d, k) else sched.next_shift_of_team(team, d, k)
        out |= {t.id for t in sched.paired_teams(team, sd, sk)}
    except ValueError:  # 不固定班组没安排班
        pass
    return out


def _acting(db: Session, user: User) -> int | None:
    """厂部 / 车间管理员正在看自己范围内的某个班组时，返回这个班组单位。

    只认本次请求里发请求的那个账号（security.get_current_user 记下请求头），查别人的权限时不受影响。"""
    try:
        want = int(getattr(user, "acting_header", None))
    except (TypeError, ValueError):
        return None
    from . import areas

    return want if want in areas.departments_of(db, user) else None


def plant_of(db: Session, dept: int | None, shop: int | None, plant: int | None) -> int | None:
    if dept is not None:
        return db.scalar(select(Department.plant_id).where(Department.id == dept))
    if shop is not None:
        return db.scalar(select(Plant.id).join(Workshop, Workshop.plant == Plant.code).where(Workshop.id == shop))
    return plant


def as_group_admin(db: Session, own: dict, same_plant: bool = False) -> dict:
    """在下属班组里的权限 = 内置「班组管理员」角色。全厂范围和全厂一份的功能（拓扑图、WinCC、运营总览）仍看自己的角色。"""
    top = db.scalar(select(Role).where(Role.code == "dept_admin"))
    top = normalize(top.permissions if top else {})
    out = {}
    for k in PERMS:
        v = top[k]
        if k in NO_DEPT or k == "equipment.view" or own[k] == "all" or (same_plant and own[k] == "plant"):
            v = own[k]
        elif v in ("plant", "all"):  # 代管最多到本单位
            v = "dept" if "dept" in PERMS[k] else MEMBER_PERMS[k]
        out[k] = v
    return out


def who(db: Session, user: User, *, sched: Schedule | None = None) -> Who:
    if user.role == "admin":
        return Who(user, {}, user.worker_id if user.is_company_admin else None, None, sched=sched)
    worker = db.get(Worker, user.worker_id) if user.worker_id else None
    role = role_of(db, worker)
    from . import departments

    perms = normalize(role.permissions if role else MEMBER_PERMS)
    team_id = worker.team_id if worker else user.team_id
    dept = (worker.department_id if worker else None) or departments.dept_of_team(db, team_id)
    if sched is None and (team_id is not None or worker is not None):
        from .schedule_service import load_schedule

        sched = load_schedule(db)
    duty, on_loan = on_duty_group(db, worker, sched) or (set(), False)
    group = group_ids(db, team_id, sched) | duty
    # 旧账号可能只有班组，仍能通过班组的单位取得所属厂。
    plant = plant_of(db, dept, worker.workshop_id if worker else None, worker.plant_id if worker else None)
    depts, teams = set(), set()
    if plant is not None:
        depts = set(db.scalars(select(Department.id).where(Department.plant_id == plant)))
        teams = {t.id for t in sched.teams if t.dept in depts}
    own_perms = acting_plant = None
    acting = _acting(db, user)
    if acting is not None:
        acting_plant = plant if acting in depts else plant_of(db, acting, None, None)
        here = as_group_admin(db, perms, acting in depts)
        if acting == dept:  # 自己的班组：两边取大的
            perms = {k: max(perms[k], here[k], key=RANK.get) for k in PERMS}
        else:
            own_perms, perms, group, dept = perms, here, set(), acting
    return Who(user, perms, user.worker_id, group, dept, departments.team_ids(db, dept),
               sched, own_perms, plant, depts, teams, acting_plant, on_loan)


def on_duty_group(db: Session, worker: Worker | None, sched: Schedule | None = None) -> tuple[set[int], bool] | None:
    """在岗时返回当前这一组和是否跨厂协作借调（主班组 + 合并显示的班组；统一规则，见 app/roster.py）：
    例如常白班的人时间段跨进中班，中班时能看、能操作中班那一组的任务（权限范围是「本班组」的那些）。"""
    if worker is None:
        return None
    from . import roster
    from .schedule_service import load_schedule, local_now

    sched = sched or load_schedule(db)
    cur = roster.current(db, sched, worker, local_now())
    if cur is None:
        return None
    d, k, p = cur
    main = sched.main_team_on(d, k, roster.dept_of(sched, p, worker))
    out = {p.team_id} if p.team_id is not None else set()
    if main is not None:
        out |= {t.id for t in sched.group_of(main, d, k)}
    return out, bool(p.row.loan_id)


def require(ok: bool, msg: str = "permission denied") -> None:
    if not ok:
        raise HTTPException(status.HTTP_403_FORBIDDEN, msg)


def ensure_builtin_roles(db: Session) -> None:
    """补缺失的内置角色，保留现场已自定义的同编码角色及原人员归属。"""
    have = {r.code: r for r in db.scalars(select(Role))}
    for i, (code, zh, sr, en, perms, mode, top) in enumerate(BUILTIN_ROLES):
        if code not in have:
            role = Role(code=code, name_zh=zh, name_sr=sr, name_en=en, permissions=dict(perms),
                        login_mode=mode, show_on_top=top, sort_order=i, is_builtin=True)
            db.add(role)
            have[code] = role
    db.flush()
