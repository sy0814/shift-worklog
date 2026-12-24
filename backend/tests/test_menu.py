"""顶部菜单哪些能改、哪些不能（各车间互不影响的测试在 test_workshops.py）。"""

URL = "/api/branding/menu"


def test_limits(client, admin_h):
    for key in ("home", "admin"):  # 只能改名
        assert client.put(f"{URL}/{key}", headers=admin_h, json={"hidden": True}).status_code == 400
        assert client.put(f"{URL}/{key}", headers=admin_h, json={"zh": "x", "sr": "x", "en": "x"}).json()[key]["zh"] == "x"
        client.put(f"{URL}/{key}", headers=admin_h, json={})
    assert client.put(f"{URL}/nope", headers=admin_h, json={}).status_code == 400
    assert client.put(f"{URL}/tasks", headers=admin_h, json={"zh": "长" * 41}).status_code == 422
    assert client.put(URL, headers=admin_h, json={"topology": {"zh": "x"}}).status_code == 409  # 旧页面
