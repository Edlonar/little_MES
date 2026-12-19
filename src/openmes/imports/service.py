"""CSV import of materials and work orders (US-ADM-05, EF-OF-01).

The file is checked in full before anything is written: the preview lists every
line with its errors, and the import runs only when no line is invalid (all or
nothing). Committing re-checks the file inside the same transaction.

Column headers and enumerated values are matched against their code (``quantity``,
``finished``) and against their translation in every loaded language
(``quantité``, ``Produit fini``...), so an export from a French ERP works as is.
Accents, case and spaces in headers do not matter. Separator: ``;``, ``,`` or tab.
"""

import csv
import io
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.i18n import Translator
from openmes.materials import service as materials
from openmes.materials.models import MaterialDefinition, MaterialType, TrackingRule
from openmes.materials.schemas import MaterialCreate, MaterialUpdate
from openmes.users.permissions import Permission
from openmes.users.service import require
from openmes.workorders import service as workorders
from openmes.workorders.models import WorkOrder, WorkOrderOrigin
from openmes.workorders.schemas import WorkOrderCreate

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000


class ImportKind(StrEnum):
    MATERIALS = "materials"
    WORK_ORDERS = "work_orders"


FIELDS: dict[ImportKind, tuple[str, ...]] = {
    ImportKind.MATERIALS: ("code", "name", "unit", "type", "tracking"),
    ImportKind.WORK_ORDERS: (
        "material",
        "quantity",
        "planned_start",
        "planned_end",
        "priority",
        "number",
        "erp_reference",
    ),
}
REQUIRED: dict[ImportKind, frozenset[str]] = {
    ImportKind.MATERIALS: frozenset({"code", "name"}),
    ImportKind.WORK_ORDERS: frozenset({"material", "quantity"}),
}
PERMISSIONS = {
    ImportKind.MATERIALS: Permission.MANAGE_MASTER_DATA,
    ImportKind.WORK_ORDERS: Permission.MANAGE_WORK_ORDERS,
}


def column_key(kind: ImportKind, name: str) -> str:
    """Translation key of a column header, also used as the header of the template."""
    return f"import.columns.{kind.value}.{name}"


@dataclass(frozen=True)
class Problem:
    key: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class Row:
    line: int
    values: dict[str, str]
    errors: list[Problem] = field(default_factory=list)
    # create, update or unchanged; None while the row is invalid.
    action: str | None = None


@dataclass
class Preview:
    kind: ImportKind
    columns: list[str] = field(default_factory=list)
    ignored_columns: list[str] = field(default_factory=list)
    errors: list[Problem] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    applied: bool = False

    @property
    def invalid_rows(self) -> list[Row]:
        return [r for r in self.rows if r.errors]

    @property
    def ok(self) -> bool:
        return not self.errors and not self.invalid_rows and bool(self.rows)

    def count(self, action: str) -> int:
        return sum(1 for r in self.rows if r.action == action)


def normalize(text: str) -> str:
    """Lower case, no accents, words joined by ``_``: ``Fin prévue`` -> ``fin_prevue``."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")


def _translations(translator: Translator, key: str) -> Iterable[str]:
    for catalog in translator.catalogs.values():
        value = catalog.get(key)
        if isinstance(value, str):
            yield value


def header_aliases(translator: Translator, kind: ImportKind) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for name in FIELDS[kind]:
        aliases[normalize(name)] = name
        for label in _translations(translator, column_key(kind, name)):
            aliases.setdefault(normalize(label), name)
    return aliases


def value_aliases(translator: Translator, prefix: str, codes: Iterable[str]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for code in codes:
        aliases[normalize(code)] = code
        for label in _translations(translator, f"{prefix}.{code}"):
            aliases.setdefault(normalize(label), code)
    return aliases


def decode(data: bytes) -> str:
    """UTF-8 (with or without BOM). Raises ``UnicodeDecodeError`` otherwise."""
    return data.decode("utf-8-sig")


def _delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in (";", ",", "\t")}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] else ";"


def template(translator: Translator, kind: ImportKind, lang: str) -> str:
    """Header line of an empty file to fill in, in the user's language."""
    headers = [translator.translate(lang, column_key(kind, name)) for name in FIELDS[kind]]
    return ";".join(headers) + "\r\n"


def _read(text: str, kind: ImportKind, translator: Translator, preview: Preview) -> None:
    text = text.lstrip("\ufeff")
    if not text.strip():
        preview.errors.append(Problem("import.empty"))
        return
    first_line = text.splitlines()[0]
    reader = csv.reader(io.StringIO(text), delimiter=_delimiter(first_line))
    header = next(reader)
    aliases = header_aliases(translator, kind)
    mapping: dict[int, str] = {}
    for index, raw in enumerate(header):
        name = aliases.get(normalize(raw))
        if name is None:
            if raw.strip():
                preview.ignored_columns.append(raw.strip())
            continue
        if name in mapping.values():
            preview.errors.append(Problem("import.duplicate_column", {"column": raw.strip()}))
            continue
        mapping[index] = name
    preview.columns = [name for name in FIELDS[kind] if name in mapping.values()]
    missing = sorted(REQUIRED[kind] - set(mapping.values()))
    for name in missing:
        preview.errors.append(Problem("import.missing_column", {"column": name}))
    if missing:
        return
    for line_number, cells in enumerate(reader, start=2):
        if not any(cell.strip() for cell in cells):
            continue
        if len(preview.rows) >= MAX_ROWS:
            preview.errors.append(Problem("import.too_many_rows", {"max": MAX_ROWS}))
            return
        values = {name: "" for name in preview.columns}
        for index, name in mapping.items():
            values[name] = cells[index].strip() if index < len(cells) else ""
        preview.rows.append(Row(line=line_number, values=values))
    if not preview.rows:
        preview.errors.append(Problem("import.empty"))


def _decimal(value: str) -> Decimal:
    cleaned = value.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    return Decimal(cleaned.replace(",", "."))


_DATE_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y")


def parse_local_datetime(value: str, tz: str) -> datetime:
    """ISO (``2026-12-20``, ``2026-12-20 10:00``) or day first (``20/12/2026 10:00``),
    read in the site's timezone. A date alone means midnight."""
    value = value.strip()
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(value, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=ZoneInfo(tz)).astimezone(UTC)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(value) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(tz))
    return parsed.astimezone(UTC)


# --- Materials ------------------------------------------------------------------------


def _material_payload(
    row: Row, existing: MaterialDefinition | None, translator: Translator
) -> MaterialCreate | None:
    v = row.values
    type_codes = [t.value for t in MaterialType]
    types = {
        **value_aliases(translator, "material.type_abbr", type_codes),
        **value_aliases(translator, "material.types", type_codes),
    }
    rules = value_aliases(translator, "material.tracking_rules", [t.value for t in TrackingRule])

    def pick(name: str, aliases: dict[str, str], current: str | None, default: str) -> str:
        raw = v.get(name, "")
        if not raw:
            return current or default
        code = aliases.get(normalize(raw))
        if code is None:
            row.errors.append(Problem("import.invalid_value", {"column": name, "value": raw}))
            return default
        return code

    code = v["code"]
    name = v.get("name") or (existing.name if existing else "")
    unit = v.get("unit") or (existing.unit if existing else "pcs")
    material_type = pick(
        "type", types, existing.material_type if existing else None, MaterialType.FINISHED
    )
    tracking = pick("tracking", rules, existing.tracking if existing else None, TrackingRule.NONE)
    if not code:
        row.errors.append(Problem("import.required", {"column": "code"}))
    if not name:
        row.errors.append(Problem("import.required", {"column": "name"}))
    for column, value, limit in (("code", code, 64), ("name", name, 200), ("unit", unit, 16)):
        if len(value) > limit:
            row.errors.append(Problem("import.too_long", {"column": column, "max": limit}))
    if row.errors:
        return None
    return MaterialCreate(
        code=code,
        name=name,
        unit=unit,
        material_type=MaterialType(material_type),
        tracking=TrackingRule(tracking),
    )


def _check_materials(
    session: Session, ctx: AuditContext, preview: Preview, translator: Translator
) -> list[tuple[Row, MaterialCreate, MaterialDefinition | None]]:
    seen: dict[str, int] = {}
    plan = []
    for row in preview.rows:
        code = row.values["code"]
        if code in seen:
            row.errors.append(Problem("import.duplicate_in_file", {"line": seen[code]}))
            continue
        seen[code] = row.line
        existing = materials.find_material(session, ctx, code) if code else None
        payload = _material_payload(row, existing, translator)
        if payload is None:
            continue
        if existing is None:
            row.action = "create"
        else:
            changed = (
                existing.name != payload.name
                or existing.unit != payload.unit
                or existing.material_type != payload.material_type.value
                or existing.tracking != payload.tracking.value
            )
            row.action = "update" if changed else "unchanged"
        plan.append((row, payload, existing))
    return plan


def _apply_materials(
    session: Session,
    ctx: AuditContext,
    plan: list[tuple[Row, MaterialCreate, MaterialDefinition | None]],
) -> None:
    for row, payload, existing in plan:
        if row.action == "create":
            materials.create_material(session, ctx, payload)
        elif row.action == "update" and existing is not None:
            materials.update_material(
                session,
                ctx,
                existing,
                MaterialUpdate(
                    name=payload.name,
                    unit=payload.unit,
                    material_type=payload.material_type,
                    tracking=payload.tracking,
                ),
            )


# --- Work orders ----------------------------------------------------------------------


def _check_work_orders(
    session: Session, ctx: AuditContext, preview: Preview, tz: str
) -> list[WorkOrderCreate]:
    numbers: dict[str, int] = {}
    plan = []
    for row in preview.rows:
        v = row.values
        errors = row.errors
        material = None
        if not v["material"]:
            errors.append(Problem("import.required", {"column": "material"}))
        else:
            material = materials.find_material(session, ctx, v["material"])
            if material is None:
                errors.append(Problem("import.material_unknown", {"code": v["material"]}))
            elif not material.is_active:
                errors.append(Problem("import.material_archived", {"code": v["material"]}))
            elif not materials.has_validated_routing(session, material.id):
                errors.append(Problem("import.no_validated_routing", {"code": v["material"]}))
        quantity = None
        try:
            quantity = _decimal(v["quantity"])
            if quantity <= 0 or not quantity.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            errors.append(Problem("import.quantity_invalid", {"value": v["quantity"]}))
            quantity = None
        dates: dict[str, datetime | None] = {}
        for column in ("planned_start", "planned_end"):
            dates[column] = None
            if v.get(column):
                try:
                    dates[column] = parse_local_datetime(v[column], tz)
                except ValueError:
                    errors.append(
                        Problem("import.date_invalid", {"column": column, "value": v[column]})
                    )
        start, end = dates["planned_start"], dates["planned_end"]
        if start and end and end < start:
            errors.append(Problem("import.dates_order"))
        priority = 0
        if v.get("priority"):
            try:
                priority = int(v["priority"])
                if not 0 <= priority <= 1000:
                    raise ValueError
            except ValueError:
                errors.append(Problem("import.priority_invalid", {"value": v["priority"]}))
        number = v.get("number", "")
        if number:
            if len(number) > 64:
                errors.append(Problem("import.too_long", {"column": "number", "max": 64}))
            elif number in numbers:
                errors.append(Problem("import.duplicate_in_file", {"line": numbers[number]}))
            elif session.scalar(
                select(WorkOrder.id).where(
                    WorkOrder.site_id == ctx.site_id, WorkOrder.number == number
                )
            ):
                errors.append(Problem("work_order.number_taken", {"number": number}))
            numbers.setdefault(number, row.line)
        erp_reference = v.get("erp_reference", "")
        if len(erp_reference) > 64:
            errors.append(Problem("import.too_long", {"column": "erp_reference", "max": 64}))
        if errors or material is None or quantity is None:
            continue
        row.action = "create"
        plan.append(
            WorkOrderCreate(
                number=number or None,
                material_id=material.id,
                quantity=quantity,
                priority=priority,
                planned_start=start,
                planned_end=end,
                origin=WorkOrderOrigin.ERP,
                erp_reference=erp_reference or None,
            )
        )
    return plan


# --- Entry point ----------------------------------------------------------------------


def run(
    session: Session,
    ctx: AuditContext,
    kind: ImportKind,
    text: str,
    translator: Translator,
    *,
    timezone: str = "UTC",
    commit: bool = False,
    filename: str | None = None,
) -> Preview:
    """Check ``text`` and, when ``commit`` is true and every line is valid, import it.

    Nothing is written when a line is invalid. The caller commits the session.
    """
    require(ctx, PERMISSIONS[kind])
    preview = Preview(kind=kind)
    if len(text.encode("utf-8")) > MAX_BYTES:
        preview.errors.append(Problem("import.too_large", {"max_mb": MAX_BYTES // (1024 * 1024)}))
        return preview
    try:
        _read(text, kind, translator, preview)
    except csv.Error as exc:
        preview.errors.append(Problem("import.unreadable", {"detail": str(exc)}))
        return preview
    if preview.errors:
        return preview
    if kind is ImportKind.MATERIALS:
        material_plan = _check_materials(session, ctx, preview, translator)
        if commit and preview.ok:
            _apply_materials(session, ctx, material_plan)
    else:
        wo_plan = _check_work_orders(session, ctx, preview, timezone)
        if commit and preview.ok:
            for data in wo_plan:
                workorders.create_work_order(session, ctx, data)
    if commit and preview.ok:
        preview.applied = True
        audit.record(
            session,
            ctx,
            entity_type="import",
            entity_id=None,
            action="import",
            after={
                "kind": kind.value,
                "file": filename,
                "rows": len(preview.rows),
                "created": preview.count("create"),
                "updated": preview.count("update"),
                "unchanged": preview.count("unchanged"),
            },
        )
    return preview
