"""Optional catalog data (型号 / 厂家 / 参数 / 适用设备) is tracked in the catalog, not as an issue."""

import io

from openpyxl import load_workbook

from .test_spares import BASE, api_part, api_receive, api_stock, spare_workshop  # noqa: F401
from .test_spares_excel import commit, preview


def codes(client, w, **params):
    response = client.get(BASE, headers=w["h"], params={"page_size": 200, **params})
    assert response.status_code == 200, response.text
    return {item["code"]: item for item in response.json()["items"]}


def test_catalog_marks_and_filters_missing_optional_fields(client, spare_workshop):
    w = spare_workshop
    full = api_part(client, w, code="FULL", manufacturer="Siemens", technical_parameters="24V DC")
    bare = api_part(client, w, code="BARE", model="", manufacturer="  未知 ", technical_parameters="-", equipment_ids=[])
    no_maker = api_part(client, w, code="NOMAKER", technical_parameters="8 AO")
    assert full["missing_fields"] == []
    assert bare["missing_fields"] == ["model", "manufacturer", "technical_parameters", "equipment"]
    assert no_maker["missing_fields"] == ["manufacturer"]
    assert set(codes(client, w)) == {"FULL", "BARE", "NOMAKER"}
    assert set(codes(client, w, incomplete="any")) == {"BARE", "NOMAKER"}
    assert set(codes(client, w, incomplete="manufacturer")) == {"BARE", "NOMAKER"}
    assert set(codes(client, w, incomplete="model")) == {"BARE"}
    assert set(codes(client, w, incomplete="equipment")) == {"BARE"}
    assert set(codes(client, w, incomplete="technical_parameters")) == {"BARE"}
    assert client.get(BASE, headers=w["h"], params={"incomplete": "bogus"}).status_code == 422

    # Filling a field clears its marker at once, no self-check needed.
    response = client.patch(f"{BASE}/{no_maker['id']}", headers=w["h"], json={"manufacturer": "ABB"})
    assert response.status_code == 200, response.text
    assert response.json()["missing_fields"] == []
    assert set(codes(client, w, incomplete="any")) == {"BARE"}


def test_filtered_export_can_be_filled_and_imported_back_without_touching_stock(client, spare_workshop):
    w = spare_workshop
    part = api_part(client, w, code="FILLME", manufacturer="")
    api_part(client, w, code="DONE", manufacturer="Siemens", technical_parameters="x")
    api_receive(client, w, part, 4)
    before = api_stock(client, w, part)
    response = client.get(BASE + "/export", headers=w["h"], params={"incomplete": "manufacturer", "lang": "zh"})
    assert response.status_code == 200, response.text
    wb = load_workbook(io.BytesIO(response.content))
    sheet = wb.worksheets[0]
    assert [row[0] for row in list(sheet.values)[1:]] == ["FILLME"]
    header = [cell.value for cell in sheet[1]]
    sheet.cell(2, header.index("生产厂家") + 1, "Schneider")
    sheet.cell(2, header.index("主要技术参数") + 1, "24V DC, 8 AO")
    sheet.cell(2, header.index("数量") + 1, 999)  # quantities in a data import are ignored
    output = io.BytesIO()
    wb.save(output)
    checked = preview(client, w, data=output.getvalue())
    assert checked["valid"], checked
    assert commit(client, w, checked).status_code == 200
    after = api_stock(client, w, part)
    assert after["manufacturer"] == "Schneider" and after["technical_parameters"] == "24V DC, 8 AO"
    assert after["missing_fields"] == []
    assert after["quantity"] == before["quantity"] and after["balances"] == before["balances"]
    assert after["name"] == before["name"] and after["model"] == before["model"]
    assert set(codes(client, w, incomplete="any")) == set()

