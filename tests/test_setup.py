"""M-15 / UC-01: first-start wizard."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.materials import service as materials
from openmes.materials.models import RoutingStatus
from openmes.reasons.models import Reason
from openmes.users.models import Site, User
from tests.conftest import csrf_token


def test_wizard_creates_site_admin_and_starting_data(client: TestClient, db: Session) -> None:
    # No account yet: the login page leads to the wizard.
    page = client.get("/login")
    assert page.url.path == "/setup"
    token = csrf_token(client)
    client.post("/setup", data={"language": "fr", "csrf_token": token})
    page = client.get("/setup/site")
    assert "Nom du site" in page.text
    bad = client.post(
        "/setup/site",
        data={
            "site_name": "Usine",
            "site_code": "LYO",
            "timezone": "Nowhere/X",
            "csrf_token": token,
        },
    )
    assert bad.status_code == 400
    client.post(
        "/setup/site",
        data={
            "site_name": "Usine de Lyon",
            "site_code": "lyo",
            "timezone": "Europe/Paris",
            "csrf_token": token,
        },
    )
    page = client.get("/setup/admin")
    assert "Migrations" in page.text and "à jour" in page.text
    weak = client.post(
        "/setup/admin",
        data={
            "username": "admin",
            "password": "short",
            "confirm_password": "short",
            "csrf_token": token,
        },
    )
    assert weak.status_code == 400
    response = client.post(
        "/setup/admin",
        data={
            "username": "admin",
            "full_name": "Yannick G.",
            "password": "Strong-pass-1",
            "confirm_password": "Strong-pass-1",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert response.headers["location"] == "/setup/data"
    site = db.scalars(select(Site)).one()
    assert (site.code, site.timezone, site.default_language) == ("LYO", "Europe/Paris", "fr")
    admin = db.scalars(select(User)).one()
    assert admin.role == "admin" and admin.preferred_language == "fr"

    token = csrf_token(client)
    response = client.post(
        "/setup/data",
        data={"defaults": "true", "demo": "true", "next_step": "plant", "csrf_token": token},
    )
    assert response.url.path == "/referential/plant"
    assert "Atelier usinage" in response.text and "motifs par défaut chargés" in response.text
    assert db.scalars(select(Reason)).first() is not None
    from openmes.audit.service import AuditContext

    product = materials.find_material(db, AuditContext.for_user(admin), "A12")
    assert product is not None
    routing = materials.validated_routing(db, product.id)
    assert routing is not None and routing.status == RoutingStatus.VALIDATED
    assert len(routing.operations) == 4
    bom = materials.validated_bom(db, product.id)
    assert bom is not None and len(bom.lines) == 3

    # Once done, the first steps are closed.
    assert client.get("/setup", follow_redirects=False).status_code == 303
    client.cookies.clear()
    assert client.get("/login").url.path == "/login"


def test_wizard_closed_when_accounts_exist(client: TestClient, admin: User) -> None:
    token = csrf_token(client)
    response = client.post(
        "/setup/admin",
        data={
            "username": "intruder",
            "password": "Strong-pass-1",
            "confirm_password": "Strong-pass-1",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert client.get("/setup/data", follow_redirects=False).status_code == 303  # login first
