def test_rest_day_overtime_edit(client, admin_h):
    day = "2031-03-09"
    team = client.post("/api/teams", headers=admin_h, json={
        "name_zh": "临时出勤测试组", "kind": "cycle", "pattern": ["day", "off"],
        "cycle_start": "2031-03-08", "is_main": False, "active_from": day, "active_to": day,
    }).json()
    wid = client.post("/api/workers", headers=admin_h, json={
        "name": "Temporary shift", "team_id": team["id"],
    }).json()["id"]
    params = {"start": day, "end": day, "team_id": team["id"]}
    body = {"worker_id": wid, "day": day, "status": "present"}

    def cell():
        return client.get("/api/attendance", headers=admin_h, params=params).json()["cells"][str(wid)][day]

    def overtime(until):
        r = client.post("/api/overtime", headers=admin_h, json={
            "day": day, "worker_ids": [wid], "until": until,
        })
        assert r.status_code == 201, r.text
        return r.json()

    assert cell()["status"] == "off"
    r = client.put("/api/attendance", headers=admin_h, json=body | {"shift_kind": "day"})
    assert r.status_code == 200, r.text
    first = overtime("17:00")[0]
    assert first["hours"] == 2
    assert overtime("16:00")[0]["id"] == first["id"]
    assert overtime("15:00") == []
    assert not client.get("/api/overtime", headers=admin_h, params=params).json()

    hours = "07:00-11:00,12:00-14:00"
    r = client.put("/api/attendance", headers=admin_h, json=body | {"hours": hours})
    assert r.status_code == 200, r.text
    assert cell()["hours"] == hours
    assert overtime("17:00")[0]["hours"] == 3
    assert overtime("15:00")[0]["hours"] == 1
    for url in ("/api/overtime", "/api/overtime/people"):
        rows = client.get(url, headers=admin_h, params=params).json()
        assert [row["hours"] for row in rows] == [1]
    assert overtime("14:00") == []
    bad = body | {"hours": "07:00-12:00,11:00-14:00"}
    assert client.put("/api/attendance", headers=admin_h, json=bad).status_code == 400
    batch = {"worker_ids": [wid], "start": day, "end": day, "status": "present", "hours": "22:00-06:00"}
    r = client.put("/api/attendance/batch", headers=admin_h, json=batch)
    assert r.status_code == 200, r.text
    assert cell()["shift_kind"] == "night"
    assert overtime("07:00")[0]["hours"] == 1

    # 还原休息日时，清掉该人的个人加班，保留同组其他人和全班的记录。
    other = client.post("/api/workers", headers=admin_h, json={
        "name": "Other worker", "team_id": team["id"],
    }).json()["id"]
    for target in ({"worker_ids": [other]}, {"team_id": team["id"]}):
        r = client.post("/api/overtime", headers=admin_h, json={
            **target, "day": day, "shift_kind": "day", "until": "17:00",
        })
        assert r.status_code == 201, r.text
    reset = body | {"status": "default"}
    r = client.put("/api/attendance", headers=admin_h, json=reset)
    assert r.status_code == 200 and cell()["status"] == "off"
    rows = client.get("/api/overtime", headers=admin_h, params=params).json()
    assert {row["worker_id"] for row in rows} == {other, None}
    people = client.get("/api/overtime/people", headers=admin_h, params=params).json()
    assert all(row["worker_id"] != wid for row in people)

    # 没改出勤、只加了班，也能单独还原。
    r = client.put("/api/attendance/batch", headers=admin_h, json={
        "worker_ids": [other], "start": day, "end": day, "status": "default",
    })
    assert r.status_code == 200, r.text
    rows = client.get("/api/overtime", headers=admin_h, params=params).json()
    assert [row["team_id"] for row in rows] == [team["id"]]
