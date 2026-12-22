def test_hours_templates(client, admin_h, leader_h):
    url = "/api/hours-templates"
    item = {"name": "分段 A", "hours": "07:15-12:00,14:00-17:00"}
    r = client.put(url, headers=admin_h, json=item)
    assert r.status_code == 200, r.text
    assert item in client.get(url, headers=admin_h).json()
    assert item not in client.get(url, headers=leader_h).json()
    assert client.delete(url, headers=leader_h, params={"name": item["name"]}).status_code == 200
    assert item in client.get(url, headers=admin_h).json()
    bad = item | {"hours": "07:00-13:00,12:00-17:00"}
    assert client.put(url, headers=admin_h, json=bad).status_code == 400
    assert item in client.get(url, headers=admin_h).json()
    updated = item | {"hours": "22:00-24:00,01:00-06:00"}
    rows = client.put(url, headers=admin_h, json=updated).json()
    assert updated in rows and item not in rows
    assert client.delete(url, headers=admin_h, params={"name": item["name"]}).status_code == 200
    assert updated not in client.get(url, headers=admin_h).json()
