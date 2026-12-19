"""Downtime and scrap reason trees: category > reason (US-ADM-04, EF-PERF-02).

A reason that has been used is archived, never deleted, so reasons are archived
instead of deleted in every case. Planned / unplanned is carried by the category.
"""

import json
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.errors import ConflictError, NotFoundError, ServiceError
from openmes.plant.models import WorkUnit
from openmes.reasons.models import Reason, ReasonCategory, ReasonKind
from openmes.reasons.schemas import CategoryCreate, CategoryData, ReasonData
from openmes.users.permissions import Permission
from openmes.users.service import require

DEFAULTS_FILE = Path(__file__).with_name("defaults.json")


def _site_id(ctx: AuditContext) -> uuid.UUID:
    if ctx.site_id is None:
        raise ServiceError("error.site_required")
    return ctx.site_id


def list_tree(
    session: Session, ctx: AuditContext, kind: ReasonKind, include_archived: bool = True
) -> list[ReasonCategory]:
    require(ctx, Permission.VIEW_QUEUE)
    stmt = (
        select(ReasonCategory)
        .where(ReasonCategory.site_id == ctx.site_id, ReasonCategory.kind == kind.value)
        .order_by(ReasonCategory.sort_order, ReasonCategory.code)
        .options(selectinload(ReasonCategory.reasons).selectinload(Reason.work_units))
        # Reload collections already in the session, so a reorder shows at once.
        .execution_options(populate_existing=True)
    )
    if not include_archived:
        stmt = stmt.where(ReasonCategory.is_archived.is_(False))
    return list(session.scalars(stmt).all())


def reasons_for_work_unit(
    session: Session, ctx: AuditContext, kind: ReasonKind, work_unit_id: uuid.UUID
) -> list[Reason]:
    """Active reasons offered on a station, in tablet display order (used by the shop floor)."""
    out: list[Reason] = []
    for category in list_tree(session, ctx, kind, include_archived=False):
        for reason in category.reasons:
            units = {u.id for u in reason.work_units}
            if not reason.is_archived and (not units or work_unit_id in units):
                out.append(reason)
    return out


def get_category(session: Session, ctx: AuditContext, category_id: uuid.UUID) -> ReasonCategory:
    require(ctx, Permission.VIEW_QUEUE)
    category = session.get(ReasonCategory, category_id)
    if category is None or category.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return category


def get_reason(session: Session, ctx: AuditContext, reason_id: uuid.UUID) -> Reason:
    require(ctx, Permission.VIEW_QUEUE)
    reason = session.get(Reason, reason_id)
    if reason is None or reason.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return reason


def _next_order(siblings: Sequence[ReasonCategory | Reason]) -> int:
    return max((s.sort_order for s in siblings), default=0) + 10


def _check_category_code(
    session: Session, ctx: AuditContext, kind: str, code: str, exclude: uuid.UUID | None = None
) -> None:
    stmt = select(ReasonCategory.id).where(
        ReasonCategory.site_id == ctx.site_id,
        ReasonCategory.kind == kind,
        ReasonCategory.code == code,
    )
    if exclude is not None:
        stmt = stmt.where(ReasonCategory.id != exclude)
    if session.scalar(stmt):
        raise ConflictError("reason.code_taken", code=code)


def _check_reason_code(
    session: Session, ctx: AuditContext, kind: str, code: str, exclude: uuid.UUID | None = None
) -> None:
    stmt = select(Reason.id).where(
        Reason.site_id == ctx.site_id, Reason.kind == kind, Reason.code == code
    )
    if exclude is not None:
        stmt = stmt.where(Reason.id != exclude)
    if session.scalar(stmt):
        raise ConflictError("reason.code_taken", code=code)


def create_category(session: Session, ctx: AuditContext, data: CategoryCreate) -> ReasonCategory:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    code = data.code.strip()
    _check_category_code(session, ctx, data.kind.value, code)
    category = ReasonCategory(
        site_id=_site_id(ctx),
        kind=data.kind.value,
        code=code,
        name=data.name.strip(),
        # Only stops can be planned (taken out of the OEE opening time).
        planned=data.planned and data.kind is ReasonKind.DOWNTIME,
        sort_order=_next_order(list_tree(session, ctx, data.kind)),
    )
    session.add(category)
    session.flush()
    audit.record(
        session,
        ctx,
        entity_type="reason_category",
        entity_id=category.id,
        action="create",
        after=category.audit_snapshot(),
    )
    return category


def update_category(
    session: Session, ctx: AuditContext, category_id: uuid.UUID, data: CategoryData
) -> ReasonCategory:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    category = get_category(session, ctx, category_id)
    code = data.code.strip()
    _check_category_code(session, ctx, category.kind, code, exclude=category.id)
    before = category.audit_snapshot()
    category.code = code
    category.name = data.name.strip()
    category.planned = data.planned and category.kind == ReasonKind.DOWNTIME.value
    old, new = audit.changed_fields(before, category.audit_snapshot())
    if new:
        audit.record(
            session,
            ctx,
            entity_type="reason_category",
            entity_id=category.id,
            action="update",
            before=old,
            after=new,
        )
    return category


def _work_units(session: Session, ctx: AuditContext, ids: list[uuid.UUID]) -> list[WorkUnit]:
    units = []
    for unit_id in dict.fromkeys(ids):
        unit = session.get(WorkUnit, unit_id)
        if unit is None or unit.site_id != ctx.site_id:
            raise ServiceError("reason.work_unit_invalid")
        units.append(unit)
    return units


def _check_target_category(
    session: Session, ctx: AuditContext, category_id: uuid.UUID, kind: str | None = None
) -> ReasonCategory:
    category = get_category(session, ctx, category_id)
    if kind is not None and category.kind != kind:
        raise ServiceError("reason.category_kind_mismatch")
    if category.is_archived:
        raise ConflictError("reason.category_archived")
    return category


def create_reason(session: Session, ctx: AuditContext, data: ReasonData) -> Reason:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    category = _check_target_category(session, ctx, data.category_id)
    code = data.code.strip()
    _check_reason_code(session, ctx, category.kind, code)
    reason = Reason(
        site_id=_site_id(ctx),
        kind=category.kind,
        category=category,
        code=code,
        name=data.name.strip(),
        sort_order=_next_order(category.reasons),
        work_units=_work_units(session, ctx, data.work_unit_ids),
    )
    session.add(reason)
    session.flush()
    audit.record(
        session,
        ctx,
        entity_type="reason",
        entity_id=reason.id,
        action="create",
        after=reason.audit_snapshot(),
    )
    return reason


def update_reason(
    session: Session, ctx: AuditContext, reason_id: uuid.UUID, data: ReasonData
) -> Reason:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    reason = get_reason(session, ctx, reason_id)
    code = data.code.strip()
    _check_reason_code(session, ctx, reason.kind, code, exclude=reason.id)
    before = reason.audit_snapshot()
    if data.category_id != reason.category_id:
        category = _check_target_category(session, ctx, data.category_id, reason.kind)
        reason.category = category
        reason.sort_order = _next_order(category.reasons)
    reason.code = code
    reason.name = data.name.strip()
    reason.work_units = _work_units(session, ctx, data.work_unit_ids)
    session.flush()
    old, new = audit.changed_fields(before, reason.audit_snapshot())
    if new:
        audit.record(
            session,
            ctx,
            entity_type="reason",
            entity_id=reason.id,
            action="update",
            before=old,
            after=new,
        )
    return reason


def set_category_archived(
    session: Session, ctx: AuditContext, category_id: uuid.UUID, archived: bool
) -> ReasonCategory:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    category = get_category(session, ctx, category_id)
    if archived and any(not r.is_archived for r in category.reasons):
        raise ConflictError("reason.category_has_active_reasons")
    if category.is_archived != archived:
        category.is_archived = archived
        audit.record(
            session,
            ctx,
            entity_type="reason_category",
            entity_id=category.id,
            action="archive" if archived else "restore",
            before={"is_archived": not archived},
            after={"is_archived": archived},
        )
    return category


def set_reason_archived(
    session: Session, ctx: AuditContext, reason_id: uuid.UUID, archived: bool
) -> Reason:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    reason = get_reason(session, ctx, reason_id)
    if not archived and reason.category.is_archived:
        raise ConflictError("reason.category_archived")
    if reason.is_archived != archived:
        reason.is_archived = archived
        audit.record(
            session,
            ctx,
            entity_type="reason",
            entity_id=reason.id,
            action="archive" if archived else "restore",
            before={"is_archived": not archived},
            after={"is_archived": archived},
        )
    return reason


def _swap(items: Sequence[ReasonCategory | Reason], index: int, direction: int) -> bool:
    other = index + direction
    if other < 0 or other >= len(items):
        return False
    # Renumber first so that equal sort orders (imports, old data) still move.
    for i, item in enumerate(items):
        item.sort_order = (i + 1) * 10
    items[index].sort_order, items[other].sort_order = (
        items[other].sort_order,
        items[index].sort_order,
    )
    return True


def move_category(
    session: Session, ctx: AuditContext, category_id: uuid.UUID, direction: int
) -> None:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    category = get_category(session, ctx, category_id)
    siblings = list_tree(session, ctx, ReasonKind(category.kind))
    index = next(i for i, c in enumerate(siblings) if c.id == category.id)
    if _swap(siblings, index, 1 if direction > 0 else -1):
        audit.record(
            session,
            ctx,
            entity_type="reason_category",
            entity_id=category.id,
            action="reorder",
            after={"sort_order": category.sort_order},
        )


def move_reason(session: Session, ctx: AuditContext, reason_id: uuid.UUID, direction: int) -> None:
    """Move a reason up or down in the tablet display order of its category."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    reason = get_reason(session, ctx, reason_id)
    siblings = sorted(reason.category.reasons, key=lambda r: (r.sort_order, r.code))
    index = next(i for i, r in enumerate(siblings) if r.id == reason.id)
    if _swap(siblings, index, 1 if direction > 0 else -1):
        audit.record(
            session,
            ctx,
            entity_type="reason",
            entity_id=reason.id,
            action="reorder",
            after={"sort_order": reason.sort_order},
        )


def load_defaults(session: Session, ctx: AuditContext, language: str) -> int:
    """Load the default reason set, named in ``language`` (English if not available).

    Codes that already exist are skipped, so loading twice adds nothing.
    Returns the number of reasons created.
    """
    require(ctx, Permission.MANAGE_MASTER_DATA)
    data: dict[str, Any] = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
    base = language.split("-")[0]

    def name(names: dict[str, str]) -> str:
        return names.get(language) or names.get(base) or names["en"]

    created = 0
    for kind in ReasonKind:
        existing = {c.code: c for c in list_tree(session, ctx, kind)}
        for cat in data[kind.value]:
            category = existing.get(cat["code"])
            if category is None:
                category = create_category(
                    session,
                    ctx,
                    CategoryCreate(
                        kind=kind,
                        code=cat["code"],
                        name=name(cat["name"]),
                        planned=cat.get("planned", False),
                    ),
                )
            for item in cat["reasons"]:
                taken = session.scalar(
                    select(Reason.id).where(
                        Reason.site_id == ctx.site_id,
                        Reason.kind == kind.value,
                        Reason.code == item["code"],
                    )
                )
                if taken or category.is_archived:
                    continue
                create_reason(
                    session,
                    ctx,
                    ReasonData(category_id=category.id, code=item["code"], name=name(item["name"])),
                )
                created += 1
    return created
