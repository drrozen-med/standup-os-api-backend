from shared.models import (
    MeetingState as BaseMeetingState,
    StateTransition as BaseStateTransition,
    Participant as BaseParticipant,
)
from shared.exceptions import InvalidTransitionError, StateStoreError


class Participant(BaseParticipant):
    """Extended participant with additional methods for meeting conductor."""

    pass


class MeetingState(BaseMeetingState):
    """Extended meeting state with additional methods for meeting conductor."""

    pass


class StateTransition(BaseStateTransition):
    """Extended state transition with additional methods for meeting conductor."""

    pass
