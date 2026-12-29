"""Domain exceptions. `app/api/errors.py` is the only place that turns them into responses."""

from collections.abc import Mapping


class AppError(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    message = "Internal server error"

    def __init__(
        self,
        code: str | None = None,
        message: str | None = None,
        *,
        details: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.code = code or type(self).code
        self.message = message or type(self).message
        self.details = dict(details or {})
        self.headers = dict(headers or {})
        super().__init__(f"{self.code}: {self.message}")


class NotAuthenticatedError(AppError):
    status_code, code, message = 401, "NOT_AUTHENTICATED", "Authentication required"


class PaymentRequiredError(AppError):
    status_code, code, message = 402, "PAYMENT_REQUIRED", "Payment required"


class PermissionDeniedError(AppError):
    status_code, code, message = 403, "FORBIDDEN", "Not allowed"


class NotFoundError(AppError):
    status_code, code, message = 404, "NOT_FOUND", "Resource not found"


class ConflictError(AppError):
    status_code, code, message = 409, "CONFLICT", "Conflict"


class UnprocessableError(AppError):
    status_code, code, message = 422, "VALIDATION_ERROR", "Validation failed"


class RateLimitedError(AppError):
    status_code, code, message = 429, "RATE_LIMITED", "Too many requests"


class ExternalServiceError(AppError):
    status_code, code, message = 502, "EXTERNAL_SERVICE_ERROR", "Upstream service failed"


class ServiceUnavailableError(AppError):
    status_code, code, message = 503, "SERVICE_UNAVAILABLE", "Service temporarily unavailable"
