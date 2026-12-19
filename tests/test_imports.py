"""US-ADM-05: CSV import of materials and work orders, all or nothing, with a preview."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.audit.service import AuditContext
from openmes.core.i18n import CORE_LOCALES_DIR, Translator
from openmes.imports import service
from openmes.imports.service import ImportKind
from openmes.materials import service as materials
from openmes.materials.models import MaterialDefinition
from openmes.materials.schemas import MaterialCreate
from openmes.users.models import User
from openmes.workorders.models import WorkOrder
from tests.conftest import make_producible

T = Translator([CORE_LOCALES_DIR])


def _count(db: Session, model: type) -> int:
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_materials_import_with_french_headers_and_labels(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    text = (
        "\ufeffCode;Libellé;Unité;Type;Traçabilité;Commentaire\n"
        "A12;Carter A12;pcs;Produit fini;Par lot;x\n"
        "J4;Joint J4;pcs;raw;none;\n"
    )
    preview = service.run(db, ctx, ImportKind.MATERIALS, text, T)
    assert preview.ok and not preview.applied
    assert preview.ignored_columns == ["Commentaire"]
    assert _count(db, MaterialDefinition) == 0  # preview writes nothing
    preview = service.run(db, ctx, ImportKind.MATERIALS, text, T, commit=True, filename="a.csv")
    db.commit()
    assert preview.applied and preview.count("create") == 2
    a12 = materials.find_material(db, ctx, "A12")
    assert a12 is not None and (a12.material_type, a12.tracking) == ("finished", "lot")
    entry = db.scalars(select(AuditEntry).where(AuditEntry.entity_type == "import")).one()
    assert entry.after == {
        "kind": "materials",
        "file": "a.csv",
        "rows": 2,
        "created": 2,
        "updated": 0,
        "unchanged": 0,
    }


def test_materials_reimport_updates_and_reports_unchanged(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    materials.create_material(db, ctx, MaterialCreate(code="A12", name="Old"))
    materials.create_material(db, ctx, MaterialCreate(code="B3", name="Cover"))
    db.commit()
    text = "code,name\nA12,Housing\nB3,Cover\n"
    preview = service.run(db, ctx, ImportKind.MATERIALS, text, T, commit=True)
    db.commit()
    assert [r.action for r in preview.rows] == ["update", "unchanged"]
    a12 = materials.find_material(db, ctx, "A12")
    assert a12 is not None and a12.name == "Housing"


def test_all_or_nothing_with_line_errors(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    text = "code;name;type\nA12;Housing;finished\nB3;;finished\nC7;Flange;banana\nA12;Again;raw\n"
    preview = service.run(db, ctx, ImportKind.MATERIALS, text, T, commit=True)
    assert not preview.ok and not preview.applied
    errors = {r.line: [p.key for p in r.errors] for r in preview.rows if r.errors}
    assert errors == {
        3: ["import.required"],
        4: ["import.invalid_value"],
        5: ["import.duplicate_in_file"],
    }
    db.rollback()
    assert _count(db, MaterialDefinition) == 0


def test_missing_required_column(db: Session, admin: User) -> None:
    preview = service.run(
        db, AuditContext.for_user(admin), ImportKind.MATERIALS, "name\nX\n", T, commit=True
    )
    assert [p.key for p in preview.errors] == ["import.missing_column"]
    assert preview.errors[0].params == {"column": "code"}


def test_work_orders_import(db: Session, admin: User, lead: User) -> None:
    admin_ctx, lead_ctx = AuditContext.for_user(admin), AuditContext.for_user(lead)
    a12 = materials.create_material(db, admin_ctx, MaterialCreate(code="A12", name="Housing"))
    old = materials.create_material(db, admin_ctx, MaterialCreate(code="OLD", name="Old"))
    materials.set_material_active(db, admin_ctx, old, False)
    materials.create_material(db, admin_ctx, MaterialCreate(code="NEW", name="No routing"))
    db.commit()
    make_producible(db, admin, a12.id)
    bad = (
        "article;quantite;fin_prevue;priorite;ref_erp\n"
        "A12;500;20/12/2026;;ERP-1\n"
        "Z99;100;21/12/2026;;\n"
        "A12;-5;22/12/2026;;\n"
        "OLD;1;2026-12-22 10:00;5;\n"
        "A12;2;someday;2000;\n"
        "NEW;1;;;\n"
    )
    preview = service.run(db, lead_ctx, ImportKind.WORK_ORDERS, bad, T, timezone="Europe/Paris")
    keys = {r.line: [p.key for p in r.errors] for r in preview.rows}
    assert keys == {
        2: [],
        3: ["import.material_unknown"],
        4: ["import.quantity_invalid"],
        5: ["import.material_archived"],
        6: ["import.date_invalid", "import.priority_invalid"],
        7: ["import.no_validated_routing"],
    }
    good = (
        "article;quantite;fin_prevue;priorite;ref_erp;numero\n"
        "A12;500;20/12/2026 10:00;3;ERP-1;OF-1\n"
        "A12;12,5;2026-12-21;;;\n"
    )
    preview = service.run(
        db, lead_ctx, ImportKind.WORK_ORDERS, good, T, timezone="Europe/Paris", commit=True
    )
    db.commit()
    assert preview.applied
    orders = {wo.number: wo for wo in db.scalars(select(WorkOrder)).all()}
    assert set(orders) == {"OF-1", "WO-000002"}
    first = orders["OF-1"]
    assert (first.origin, first.erp_reference, first.priority) == ("erp", "ERP-1", 3)
    assert first.planned_end is not None and first.planned_end.hour == 9  # 10:00 Paris = 09:00 UTC
    assert orders["WO-000002"].quantity == Decimal("12.5")
    # Numbers already used are refused.
    again = service.run(db, lead_ctx, ImportKind.WORK_ORDERS, good, T, commit=True)
    assert not again.applied
    assert again.rows[0].errors[0].key == "work_order.number_taken"


def test_operator_cannot_import(db: Session, operator: User) -> None:
    import pytest

    from openmes.core.errors import PermissionDeniedError

    with pytest.raises(PermissionDeniedError):
        service.run(db, AuditContext.for_user(operator), ImportKind.WORK_ORDERS, "a\n", T)


def test_template_uses_user_language() -> None:
    assert service.template(T, ImportKind.WORK_ORDERS, "fr").startswith("article;quantite;")
    assert service.template(T, ImportKind.MATERIALS, "en") == "code;name;unit;type;tracking\r\n"
