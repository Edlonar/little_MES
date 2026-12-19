import pytest

from openmes.users.permissions import Permission, Role, has_permission

P = Permission


@pytest.mark.parametrize(
    ("role", "allowed", "denied"),
    [
        (
            Role.OPERATOR,
            {P.VIEW_QUEUE, P.EXECUTE_OPERATION},
            {P.MANAGE_WORK_ORDERS, P.VIEW_AUDIT, P.MANAGE_MASTER_DATA, P.MANAGE_USERS},
        ),
        (
            Role.TEAM_LEAD,
            {P.EXECUTE_OPERATION, P.MANAGE_WORK_ORDERS, P.CORRECT_DECLARATION, P.VIEW_AUDIT},
            {P.MANAGE_MASTER_DATA, P.MANAGE_USERS},
        ),
        (Role.ADMIN, set(Permission), set()),
    ],
)
def test_role_matrix(role: Role, allowed: set[Permission], denied: set[Permission]) -> None:
    for permission in allowed:
        assert has_permission(role, permission), permission
    for permission in denied:
        assert not has_permission(role, permission), permission
