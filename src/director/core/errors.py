"""Domain errors. Each maps to an HTTP status and a stable machine-readable code."""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    status_code = 400
    code = "domain_error"

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class Unauthorized(DomainError):
    status_code = 401
    code = "unauthorized"


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class UnsupportedModel(DomainError):
    status_code = 400
    code = "unsupported_model"


class PlanInvalid(DomainError):
    status_code = 422
    code = "plan_invalid"


class LLMError(DomainError):
    status_code = 502
    code = "llm_error"


class LLMOutputInvalid(LLMError):
    code = "llm_output_invalid"


class LLMOutputRetryable(LLMOutputInvalid):
    """Malformed or incomplete output that can be repaired within the call budget."""


class LLMRefusal(LLMOutputInvalid):
    """Provider refusal; never retry as a schema repair."""


class PlanDeadlineExceeded(DomainError):
    status_code = 504
    code = "plan_deadline_exceeded"


class PlanBudgetExceeded(DomainError):
    status_code = 422
    code = "plan_budget_exceeded"


class StageFailed(DomainError):
    status_code = 500
    code = "stage_failed"


class GatewayError(DomainError):
    status_code = 502
    code = "gateway_error"


class StorageUnavailable(DomainError):
    status_code = 503
    code = "storage_unavailable"


class PlanConflict(DomainError):
    status_code = 409
    code = "plan_conflict"


class InvalidIdempotencyKey(DomainError):
    status_code = 400
    code = "invalid_idempotency_key"


class IdempotencyConflict(DomainError):
    status_code = 409
    code = "idempotency_conflict"


class IdempotencyPending(DomainError):
    status_code = 409
    code = "idempotency_pending"


class IdempotencyFailed(DomainError):
    status_code = 409
    code = "idempotency_failed"


class AdmissionRejected(DomainError):
    status_code = 429
    code = "admission_rejected"

    def __init__(self, reason: str, message: str, retry_after: int) -> None:
        super().__init__(message, details={"reason": reason})
        self.retry_after = retry_after


class GatewayOutcomeUnknown(GatewayError):
    """A submission may have reached Gateway; do not automatically submit again."""

    code = "gateway_outcome_unknown"


class GatewayResponseInvalid(GatewayError):
    code = "gateway_response_invalid"
