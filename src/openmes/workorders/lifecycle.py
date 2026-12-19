"""Work order state machine.

``Created -> Planned -> Released -> In progress -> Suspended -> Completed -> Closed``,
plus ``Cancelled``. Every transition is written to the audit trail (EF-OF-02).
"""

from dataclasses import dataclass
from enum import StrEnum

from openmes.users.permissions import Permission
from openmes.workorders.models import WorkOrderStatus as S


class Action(StrEnum):
    PLAN = "plan"
    RELEASE = "release"
    START = "start"
    SUSPEND = "suspend"
    RESUME = "resume"
    COMPLETE = "complete"
    CLOSE = "close"
    CANCEL = "cancel"


@dataclass(frozen=True)
class Transition:
    sources: frozenset[S]
    target: S
    permission: Permission
    reason_required: bool = False


TRANSITIONS: dict[Action, Transition] = {
    Action.PLAN: Transition(frozenset({S.CREATED}), S.PLANNED, Permission.MANAGE_WORK_ORDERS),
    Action.RELEASE: Transition(
        frozenset({S.CREATED, S.PLANNED}), S.RELEASED, Permission.MANAGE_WORK_ORDERS
    ),
    # Until operations exist, starting and completing the order is an operator action.
    Action.START: Transition(frozenset({S.RELEASED}), S.IN_PROGRESS, Permission.EXECUTE_OPERATION),
    Action.SUSPEND: Transition(
        frozenset({S.RELEASED, S.IN_PROGRESS}),
        S.SUSPENDED,
        Permission.MANAGE_WORK_ORDERS,
        reason_required=True,
    ),
    Action.RESUME: Transition(
        frozenset({S.SUSPENDED}), S.IN_PROGRESS, Permission.MANAGE_WORK_ORDERS
    ),
    Action.COMPLETE: Transition(
        frozenset({S.IN_PROGRESS}), S.COMPLETED, Permission.EXECUTE_OPERATION
    ),
    Action.CLOSE: Transition(frozenset({S.COMPLETED}), S.CLOSED, Permission.MANAGE_WORK_ORDERS),
    Action.CANCEL: Transition(
        frozenset({S.CREATED, S.PLANNED, S.RELEASED, S.SUSPENDED}),
        S.CANCELLED,
        Permission.MANAGE_WORK_ORDERS,
        reason_required=True,
    ),
}


def available_actions(status: S | str) -> list[Action]:
    current = S(status)
    return [action for action, t in TRANSITIONS.items() if current in t.sources]
