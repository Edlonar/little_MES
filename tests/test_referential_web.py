"""Master data screens (M-11 import, M-12, M-13) and JSON API."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.materials.models import Bom, MaterialDefinition, Routing
from openmes.plant.models import Area, WorkUnit
from openmes.reasons.models import Reason, ReasonCategory
from openmes.users.models import User
from openmes.workorders.models import WorkOrder
from tests.conftest import login


def test_admin_builds_plant_and_routing_from_ui(
    client: TestClient, db: Session, admin: User
) -> None:
    token = login(client, "admin")
    assert (
        client.get("/referential", follow_redirects=False)
        .headers["location"]
        .endswith("/referential/plant")
    )
    client.post(
        "/referential/plant/nodes",
        data={"level": "area", "code": "A1", "name": "Shop", "csrf_token": token},
    )
    area = db.scalars(select(Area)).one()
    client.post(
        "/referential/plant/nodes",
        data={
            "level": "work_center",
            "parent_id": str(area.id),
            "code": "L1",
            "name": "Line 1",
            "execution_model": "discrete",
            "csrf_token": token,
        },
    )
    db.refresh(area)
    line = area.work_centers[0]
    page = client.post(
        "/referential/plant/nodes",
        data={
            "level": "work_unit",
            "parent_id": str(line.id),
            "code": "P-10",
            "name": "Cutting",
            "csrf_token": token,
        },
    )
    assert "P-10 created." in page.text and "Cutting" in page.text
    dup = client.post(
        "/referential/plant/nodes",
        data={
            "level": "work_unit",
            "parent_id": str(line.id),
            "code": "P-10",
            "name": "Again",
            "csrf_token": token,
        },
    )
    assert "already used at this level" in dup.text
    unit = db.scalars(select(WorkUnit)).one()

    client.post(
        "/referential/plant/site",
        data={
            "name": "Lyon",
            "timezone": "Europe/Paris",
            "default_language": "fr",
            "csrf_token": token,
        },
    )
    client.post(
        "/referential/shifts",
        data={
            "code": "AM",
            "name": "Morning",
            "start_time": "05:00",
            "end_time": "13:00",
            "weekdays": ["1", "2", "3", "4", "5"],
            "break_minutes": "30",
            "csrf_token": token,
        },
    )
    shifts = client.get("/referential/shifts").text
    assert "Morning" in shifts and "450 min" in shifts and "37.5 h" in shifts

    # Materials and routing (M-12).
    response = client.post(
        "/materials",
        data={"code": "A12", "name": "Housing", "tracking": "lot", "csrf_token": token},
        follow_redirects=False,
    )
    detail_url = response.headers["location"]
    client.post("/materials", data={"code": "J4", "name": "Gasket", "csrf_token": token})
    material = db.scalars(select(MaterialDefinition).where(MaterialDefinition.code == "A12")).one()
    gasket = db.scalars(select(MaterialDefinition).where(MaterialDefinition.code == "J4")).one()
    page = client.post(f"/materials/{material.id}/routings/new", data={"csrf_token": token})
    assert "Draft v1 created." in page.text
    assert "The routing has no operation." in page.text
    routing = db.scalars(select(Routing)).one()
    client.post(
        f"/routings/{routing.id}/operations",
        data={
            "sequence": "10",
            "name": "Cutting",
            "work_unit_id": str(unit.id),
            "standard_time": "0,5",
            "parameters": "length: 120 mm",
            "csrf_token": token,
        },
    )
    page = client.post(f"/routings/{routing.id}/validate", data={"csrf_token": token})
    assert "Version 1 validated." in page.text
    assert "length = 120 mm" in page.text
    assert "can no longer be changed" in page.text
    # The BOM has its own versions.
    page = client.post(f"/materials/{material.id}/boms/new", data={"csrf_token": token})
    assert "The bill of materials has no component." in page.text
    bom = db.scalars(select(Bom)).one()
    client.post(
        f"/boms/{bom.id}/lines",
        data={
            "component_id": str(gasket.id),
            "quantity": "1",
            "operation_sequence": "10",
            "csrf_token": token,
        },
    )
    page = client.post(f"/boms/{bom.id}/validate", data={"csrf_token": token})
    assert "Version 1 validated." in page.text
    assert "J4 · Gasket" in page.text and "10 Cutting" in page.text
    page = client.post(f"/materials/{material.id}/boms/new", data={"csrf_token": token})
    assert "Draft v2 created." in page.text
    db.refresh(routing)
    assert db.scalars(select(Bom).where(Bom.version == 2)).one().lines[0].component_id == gasket.id
    db.refresh(routing)
    assert routing.status == "validated"
    locked = client.post(
        f"/routings/{routing.id}/operations",
        data={
            "sequence": "20",
            "name": "x",
            "work_unit_id": str(unit.id),
            "standard_time": "1",
            "csrf_token": token,
        },
    )
    assert "Only a draft version can be changed." in locked.text
    assert client.get(detail_url).status_code == 200
    assert "Housing" in client.get("/materials?q=hous").text
    assert "Housing" not in client.get("/materials?q=zzz").text

    audit = client.get("/audit?entity_type=routing").text
    assert "Operation added" in audit


def test_reasons_screen(client: TestClient, db: Session, admin: User) -> None:
    token = login(client, "admin")
    page = client.post("/referential/reasons/defaults", data={"csrf_token": token})
    assert "default reasons loaded" in page.text and "Breakdown" in page.text
    client.post(
        "/referential/reasons/categories",
        data={"kind": "scrap", "code": "PAINT", "name": "Paint", "csrf_token": token},
    )
    category = db.scalars(select(ReasonCategory).where(ReasonCategory.code == "PAINT")).one()
    client.post(
        "/referential/reasons",
        data={
            "kind": "scrap",
            "category_id": str(category.id),
            "code": "PAINT-RUN",
            "name": "Paint run",
            "csrf_token": token,
        },
    )
    reason = db.scalars(select(Reason).where(Reason.code == "PAINT-RUN")).one()
    page = client.post(f"/referential/reasons/{reason.id}/archive", data={"csrf_token": token})
    assert "Archived." in page.text
    db.refresh(reason)
    assert reason.is_archived
    scrap = client.get("/referential/reasons?kind=scrap").text
    assert "Paint run" in scrap and "Out of tolerance" in scrap
    assert "Breakdown" not in scrap


def test_csv_import_screen_all_or_nothing(client: TestClient, db: Session, admin: User) -> None:
    token = login(client, "admin")
    template = client.get("/import/materials/template.csv")
    assert template.headers["content-type"].startswith("text/csv")
    assert template.text.lstrip("\ufeff").startswith("code;name;unit")
    bad = b"code;name\nA12;Housing\nB3;\n"
    page = client.post(
        "/import",
        data={"kind": "materials", "csrf_token": token},
        files={"file": ("items.csv", bad, "text/csv")},
    )
    assert page.status_code == 400
    assert "2 lines · 1 valid · 1 with errors" in page.text
    assert "Import (blocked)" in page.text
    assert db.scalars(select(MaterialDefinition)).first() is None

    good = b"code;name;type\nA12;Carter A12;Produit fini\nJ4;Joint;Banane\n"
    page = client.post(
        "/import",
        data={"kind": "materials", "csrf_token": token},
        files={"file": ("items.csv", good, "text/csv")},
    )
    # Not a known type: show the error, import nothing.
    assert "unknown value &#34;Banane&#34;" in page.text
    good = b"code;name;type\nA12;Carter A12;Produit fini\nJ4;Joint;MP\n"
    page = client.post(
        "/import",
        data={"kind": "materials", "csrf_token": token},
        files={"file": ("items.csv", good, "text/csv")},
    )
    assert page.status_code == 200 and "Import 2 lines" in page.text
    content = re.search(r'<textarea name="content" hidden>(.*?)</textarea>', page.text, re.S)
    assert content is not None
    import html

    done = client.post(
        "/import",
        data={
            "kind": "materials",
            "content": html.unescape(content.group(1)),
            "filename": "items.csv",
            "confirm": "1",
            "csrf_token": token,
        },
    )
    assert done.url.path == "/materials"
    assert "Import done: 2 created" in done.text
    j4 = db.scalars(select(MaterialDefinition).where(MaterialDefinition.code == "J4")).one()
    assert j4.material_type == "raw"

    latin1 = "code;name\nX;Café\n".encode("latin-1")
    page = client.post(
        "/import",
        data={"kind": "materials", "csrf_token": token},
        files={"file": ("x.csv", latin1, "text/csv")},
    )
    assert "not UTF-8" in page.text


def test_lead_reads_master_data_but_cannot_change_it(
    client: TestClient, db: Session, admin: User, lead: User
) -> None:
    token = login(client, "lead")
    page = client.get("/referential/plant").text
    assert "Read only" in page and "Add an area" not in page
    assert client.get("/referential/reasons").status_code == 200
    denied = client.post(
        "/referential/plant/nodes",
        data={"level": "area", "code": "A1", "name": "x", "csrf_token": token},
    )
    assert denied.status_code == 403
    assert client.get("/import?kind=materials").status_code == 403
    # Team leads may import work orders.
    assert client.get("/import?kind=work_orders").status_code == 200


def test_operator_does_not_see_master_data_menu(client: TestClient, operator: User) -> None:
    login(client, "operator")
    assert "/referential" not in client.get("/work-orders").text


def test_master_data_api(client: TestClient, db: Session, admin: User) -> None:
    token = login(client, "admin")
    h = {"x-csrf-token": token}
    area = client.post(
        "/api/v1/plant/nodes", json={"level": "area", "code": "A1", "name": "Shop"}, headers=h
    ).json()
    line = client.post(
        "/api/v1/plant/nodes",
        json={"level": "work_center", "parent_id": area["id"], "code": "L1", "name": "L1"},
        headers=h,
    ).json()
    unit = client.post(
        "/api/v1/plant/nodes",
        json={"level": "work_unit", "parent_id": line["id"], "code": "P1", "name": "P1"},
        headers=h,
    ).json()
    plant = client.get("/api/v1/plant").json()
    assert plant["areas"][0]["work_centers"][0]["work_units"][0]["code"] == "P1"
    bad = client.post(
        "/api/v1/plant/nodes",
        json={"level": "work_center", "parent_id": area["id"], "code": "L1", "name": "dup"},
        headers=h,
    )
    assert bad.status_code == 409 and bad.json()["error"] == "plant.code_taken"

    material = client.post(
        "/api/v1/materials", json={"code": "A12", "name": "Housing"}, headers=h
    ).json()
    routing = client.post(f"/api/v1/materials/{material['id']}/routings", headers=h).json()
    assert routing["status"] == "draft"
    routing = client.post(
        f"/api/v1/routings/{routing['id']}/operations",
        json={
            "sequence": 10,
            "name": "Cut",
            "work_unit_id": unit["id"],
            "standard_time": "0.5",
            "parameters": [{"name": "length", "value": "120 mm"}],
        },
        headers=h,
    ).json()
    assert routing["operations"][0]["parameters"] == [{"name": "length", "value": "120 mm"}]
    validated = client.post(f"/api/v1/routings/{routing['id']}/validate", headers=h)
    assert validated.json()["status"] == "validated"
    gasket = client.post("/api/v1/materials", json={"code": "J4", "name": "Gasket"}, headers=h)
    bom = client.post(f"/api/v1/materials/{material['id']}/boms", headers=h).json()
    bom = client.post(
        f"/api/v1/boms/{bom['id']}/lines",
        json={"component_id": gasket.json()["id"], "quantity": "2", "operation_sequence": 10},
        headers=h,
    ).json()
    assert bom["lines"][0]["operation_sequence"] == 10
    assert client.post(f"/api/v1/boms/{bom['id']}/validate", headers=h).json()["version"] == 1

    cat = client.post(
        "/api/v1/reason-categories",
        json={"kind": "downtime", "code": "BRK", "name": "Breakdown"},
        headers=h,
    ).json()
    client.post(
        "/api/v1/reasons",
        json={
            "category_id": cat["id"],
            "code": "B1",
            "name": "Spindle",
            "work_unit_ids": [unit["id"]],
        },
        headers=h,
    )
    tree = client.get(f"/api/v1/reasons?kind=downtime&work_unit_id={unit['id']}").json()
    assert tree[0]["reasons"][0]["work_unit_ids"] == [unit["id"]]

    csv_body = b"article;quantite\nA12;10\nNOPE;1\n"
    report = client.post(
        "/api/v1/imports/work_orders?commit=true",
        content=csv_body,
        headers={**h, "content-type": "text/csv"},
    )
    assert report.status_code == 422
    assert report.json()["rows"][1]["errors"][0]["error"] == "import.material_unknown"
    assert db.scalars(select(WorkOrder)).first() is None
    report = client.post(
        "/api/v1/imports/work_orders?commit=true",
        content=b"article;quantite\nA12;10\n",
        headers={**h, "content-type": "text/csv"},
    )
    assert report.status_code == 200 and report.json()["applied"] is True
    assert db.scalars(select(WorkOrder)).one().origin == "erp"
