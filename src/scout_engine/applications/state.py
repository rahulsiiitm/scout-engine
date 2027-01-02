from enum import StrEnum


class ApplicationState(StrEnum):
    DISCOVERED = "DISCOVERED"
    QUALIFIED = "QUALIFIED"
    QUEUED = "QUEUED"
    FILLING = "FILLING"
    READY = "READY"
    SUBMITTING = "SUBMITTING"
    CONFIRMED = "CONFIRMED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"


ALLOWED_TRANSITIONS = {
    ApplicationState.DISCOVERED: {ApplicationState.QUALIFIED, ApplicationState.SKIPPED},
    ApplicationState.QUALIFIED: {ApplicationState.QUEUED, ApplicationState.BLOCKED, ApplicationState.SKIPPED},
    ApplicationState.QUEUED: {ApplicationState.FILLING, ApplicationState.BLOCKED, ApplicationState.CANCELLED},
    ApplicationState.FILLING: {ApplicationState.READY, ApplicationState.BLOCKED, ApplicationState.FAILED, ApplicationState.CANCELLED},
    ApplicationState.READY: {ApplicationState.SUBMITTING, ApplicationState.BLOCKED, ApplicationState.CANCELLED},
    ApplicationState.SUBMITTING: {ApplicationState.CONFIRMED, ApplicationState.PENDING_VERIFICATION, ApplicationState.FAILED},
    ApplicationState.PENDING_VERIFICATION: {ApplicationState.CONFIRMED, ApplicationState.BLOCKED, ApplicationState.FAILED},
    ApplicationState.CONFIRMED: set(),
    ApplicationState.BLOCKED: {ApplicationState.QUEUED, ApplicationState.CANCELLED, ApplicationState.SKIPPED},
    ApplicationState.FAILED: {ApplicationState.QUEUED, ApplicationState.CANCELLED},
    ApplicationState.SKIPPED: {ApplicationState.QUEUED},  # intake re-check after rules or job data change
    ApplicationState.CANCELLED: set(),
}


def validate_transition(current: ApplicationState | str, target: ApplicationState | str) -> None:
    source, destination = ApplicationState(current), ApplicationState(target)
    if destination not in ALLOWED_TRANSITIONS[source]:
        raise ValueError(f"invalid application transition: {source.value} -> {destination.value}")

