import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.materials.models import MaterialDefinition
from openmes.users.models import User
from openmes.workorders.models import WorkOrder
from tests.conftest import PASSWORD, csrf_token, login, make_producible


def test_pages_require_login(client: TestClient) -> None:
    response = client.get("/work-orders?status=released", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/work-orders%3Fstatus%3Dreleased"
    htmx = client.get("/work-orders", headers={"hx-request": "true"}, follow_redirects=False)
    assert htmx.status_code == 401
    assert htmx.headers["hx-redirect"].startswith("/login")


def test_api_requires_login(client: TestClient) -> None:
    response = client.get("/api/v1/work-orders")
    assert response.status_code == 401
    assert response.json() == {"error": "error.not_authenticated"}


def test_health(client: TestClient) -> None:
    assert client.get("/api/v1/health").json()["status"] == "ok"


def test_login_page_in_browser_language(client: TestClient, operator: User) -> None:
    assert "Connexion" in client.get("/login", headers={"accept-language": "fr-FR"}).text
    assert "Sign in" in client.get("/login").text


def test_login_logout(client: TestClient, operator: User) -> None:
    token = csrf_token(client)
    bad = client.post(
        "/login", data={"username": "operator", "password": "nope", "csrf_token": token}
    )
    assert bad.status_code == 401
    assert "Invalid username or password" in bad.text
    token = login(client, "operator")
    assert client.get("/work-orders").status_code == 200
    client.post("/logout", data={"csrf_token": token})
    assert client.get("/work-orders", follow_redirects=False).status_code == 303


def test_login_rejects_open_redirect(client: TestClient, operator: User) -> None:
    token = csrf_token(client)
    response = client.post(
        "/login",
        data={
            "username": "operator",
            "password": PASSWORD,
            "next": "//evil.example",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert response.headers["location"] == "/"


def test_post_without_csrf_is_rejected(client: TestClient, admin: User) -> None:
    login(client, "admin")
    response = client.post("/materials", data={"code": "X", "name": "X"})
    assert response.status_code == 403
    api = client.post("/api/v1/materials", json={"code": "X", "name": "X"})
    assert api.status_code == 403
    assert api.json()["error"] == "error.csrf"


def test_language_choice_is_saved_on_profile(
    client: TestClient, db: Session, operator: User
) -> None:
    token = login(client, "operator")
    client.post("/language", data={"language": "fr", "csrf_token": token, "next": "/work-orders"})
    db.refresh(operator)
    assert operator.preferred_language == "fr"
    page = client.get("/work-orders", headers={"accept-language": "en"})
    assert "Ordres de fabrication" in page.text
    assert '<html lang="fr">' in page.text


def test_role_based_navigation_and_access(client: TestClient, operator: User) -> None:
    login(client, "operator")
    page = client.get("/work-orders").text
    assert "/admin/users" not in page
    assert "/audit" not in page
    assert client.get("/admin/users").status_code == 403
    assert client.get("/audit").status_code == 403
    assert client.get("/work-orders/new").status_code == 403


def test_must_change_password_redirects_to_account(
    client: TestClient, admin: User, operator: User, db: Session
) -> None:
    operator.must_change_password = True
    db.commit()
    token = csrf_token(client)
    response = client.post(
        "/login",
        data={"username": "operator", "password": PASSWORD, "csrf_token": token},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/account"


def test_admin_manages_users_from_ui(client: TestClient, db: Session, admin: User) -> None:
    token = login(client, "admin")
    response = client.post(
        "/admin/users",
        data={
            "username": "jdoe",
            "full_name": "Jane Doe",
            "role": "team_lead",
            "password": "short",
            "csrf_token": token,
        },
    )
    assert response.status_code == 400
    assert "at least 8 characters" in response.text
    client.post(
        "/admin/users",
        data={
            "username": "jdoe",
            "full_name": "Jane Doe",
            "role": "team_lead",
            "password": "Welcome-123",
            "csrf_token": token,
        },
    )
    jdoe = db.scalars(select(User).where(User.username == "jdoe")).one()
    assert jdoe.role == "team_lead"
    assert "Jane Doe" in client.get("/admin/users").text
    client.post(
        f"/admin/users/{jdoe.id}",
        data={"full_name": "Jane D.", "role": "operator", "csrf_token": token},
    )
    db.refresh(jdoe)
    assert (jdoe.role, jdoe.is_active) == ("operator", False)


def test_material_and_work_order_flow(
    client: TestClient, db: Session, admin: User, lead: User, operator: User
) -> None:
    token = login(client, "admin")
    client.post(
        "/materials",
        data={"code": "GEAR-10", "name": "Gear", "unit": "pcs", "csrf_token": token},
    )
    assert "GEAR-10" in client.get("/materials").text
    gear = db.scalars(select(MaterialDefinition).where(MaterialDefinition.code == "GEAR-10")).one()
    make_producible(db, admin, gear.id)
    client.post("/logout", data={"csrf_token": token})

    token = login(client, "lead")
    form = client.get("/work-orders/new").text
    material_id = re.search(r'<option value="([0-9a-f-]{36})"', form).group(1)  # type: ignore[union-attr]
    response = client.post(
        "/work-orders",
        data={
            "material_id": material_id,
            "quantity": "12,5",
            "planned_start": "2026-12-21T08:00",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    wo = db.scalars(select(WorkOrder)).one()
    assert str(wo.quantity) in {"12.5", "12.500000"}
    assert wo.planned_start is not None and wo.planned_start.tzinfo is not None

    # HTMX transition returns the status fragment only.
    fragment = client.post(
        f"/work-orders/{wo.id}/transitions",
        data={"action": "release"},
        headers={"hx-request": "true", "x-csrf-token": token},
    )
    assert fragment.status_code == 200
    assert fragment.text.lstrip().startswith('<article id="wo-status">')
    assert "Released" in fragment.text
    # Missing reason: the fragment shows the error, status unchanged.
    fragment = client.post(
        f"/work-orders/{wo.id}/transitions",
        data={"action": "suspend"},
        headers={"hx-request": "true", "x-csrf-token": token},
    )
    assert "A reason is required" in fragment.text
    db.refresh(wo)
    assert wo.status == "released"

    listing = client.get("/work-orders?status=released", headers={"hx-request": "true"}).text
    assert wo.number in listing and "<table" not in listing

    audit_page = client.get(f"/audit?entity_type=work_order&entity_id={wo.id}").text
    assert "Status change" in audit_page
    export = client.get("/audit.csv?entity_type=work_order")
    assert export.headers["content-type"].startswith("text/csv")
    assert wo.number in export.text


def test_json_api(client: TestClient, db: Session, admin: User) -> None:
    token = login(client, "admin")
    headers = {"x-csrf-token": token}
    material = client.post(
        "/api/v1/materials", json={"code": "AXLE", "name": "Axle"}, headers=headers
    )
    assert material.status_code == 201
    refused = client.post(
        "/api/v1/work-orders",
        json={"material_id": material.json()["id"], "quantity": "3"},
        headers=headers,
    )
    assert refused.status_code == 400
    assert refused.json()["error"] == "work_order.no_validated_routing"
    make_producible(db, admin, material.json()["id"])
    created = client.post(
        "/api/v1/work-orders",
        json={"material_id": material.json()["id"], "quantity": "3"},
        headers=headers,
    )
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "created"
    assert "release" in body["available_actions"]

    released = client.post(
        f"/api/v1/work-orders/{body['id']}/transitions",
        json={"action": "release"},
        headers=headers,
    )
    assert released.json()["status"] == "released"
    conflict = client.post(
        f"/api/v1/work-orders/{body['id']}/transitions",
        json={"action": "close"},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"] == "work_order.transition_not_allowed"

    listed = client.get("/api/v1/work-orders?status=released").json()
    assert [w["number"] for w in listed] == [body["number"]]
    assert client.get("/api/v1/openapi.json").status_code == 200
    assert db.scalars(select(AuditEntry).where(AuditEntry.entity_type == "work_order")).all()
