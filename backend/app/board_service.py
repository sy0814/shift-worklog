"""首页交接班与报告共用的班组选择和权限。"""

from fastapi import HTTPException, status

from . import permissions


def board_selection(db, sched, user, dept, d, k, team_id):
    if team_id is None:
        own_team = sched.team(user.team_id) if user.role != "admin" and user.team_id else None
        if own_team is not None and own_team.dept == dept:
            team_id = own_team.id
        else:
            rot = sched.main_team_on(d, k, dept)
            dept_teams = [t for t in sched.teams if t.dept == dept]
            if rot is None and not dept_teams:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "no teams in this department")
            team_id = rot.id if rot else dept_teams[0].id
    w = permissions.who(db, user)
    vis = w.visible_team_ids()
    if vis is not None and team_id not in vis:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not your team")
    return team_id, w
