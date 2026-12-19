"""Base roles and their permissions (EF-ADM-01 role matrix).

Permissions are checked in the service layer, so the HTMX UI and the JSON API
share the same rules.
"""

from enum import StrEnum


class Role(StrEnum):
    OPERATOR = "operator"
    TEAM_LEAD = "team_lead"
    ADMIN = "admin"


class Permission(StrEnum):
    VIEW_QUEUE = "view_queue"
    EXECUTE_OPERATION = "execute_operation"
    MANAGE_WORK_ORDERS = "manage_work_orders"
    CORRECT_DECLARATION = "correct_declaration"
    VIEW_REPORTS = "view_reports"
    VIEW_AUDIT = "view_audit"
    MANAGE_MASTER_DATA = "manage_master_data"
    MANAGE_USERS = "manage_users"


_OPERATOR = {Permission.VIEW_QUEUE, Permission.EXECUTE_OPERATION}
_TEAM_LEAD = _OPERATOR | {
    Permission.MANAGE_WORK_ORDERS,
    Permission.CORRECT_DECLARATION,
    Permission.VIEW_REPORTS,
    Permission.VIEW_AUDIT,
}
_ADMIN = _TEAM_LEAD | {Permission.MANAGE_MASTER_DATA, Permission.MANAGE_USERS}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OPERATOR: frozenset(_OPERATOR),
    Role.TEAM_LEAD: frozenset(_TEAM_LEAD),
    Role.ADMIN: frozenset(_ADMIN),
}


def has_permission(role: Role | str, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[Role(role)]
