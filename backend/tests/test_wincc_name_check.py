"""测点备注的人工核对：新点默认没核对，备注一改要重新核对。数据全是虚构的。"""

from app.db import SessionLocal
from app.models import WinccPoint, WinccSource


def _point(code):
    with SessionLocal() as db:
        db.add(WinccSource(code=code, name="demo", allowed_ip="127.0.0.1"))
        p = WinccPoint(source=code, item_id="DEMO_CHECK", name_zh="演示电流", kind="number")
        db.add(p)
        db.commit()
        return p.id


def test_verify_and_reset(client, admin_h):
    pid = _point("K")

    def put(**body):
        return client.put("/api/wincc/points", headers=admin_h, json=[{"id": pid, **body}])

    listed = client.get("/api/wincc/points", headers=admin_h).json()
    assert next(p for p in listed if p["id"] == pid)["name_checked"] is False
    assert put(name_checked=True, seen="别的名字").status_code == 409  # 看的时候名字已经变了
    assert put(name_checked=True, seen="演示电流").json()[0]["name_checked"] is True
    assert put(unit="A").json()[0]["name_checked"] is True  # 和备注无关的修改不影响
    assert put(name_zh="演示功率").json()[0]["name_checked"] is False  # 改了名又没说核对过
    assert put(name_zh="演示电压", name_checked=True).json()[0]["name_checked"] is True
    r = client.post("/api/wincc/points/import", headers=admin_h, json={"items": [{"id": pid, "text": "演示温度"}]})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.get(WinccPoint, pid).name_checked is False
