"""Structured domain and application error types."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base structured error with HTTP status and machine-readable code."""

    status_code: int = 400
    code: str = "APP_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details or {}


class ValidationError(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"


class UnauthorizedError(AppError):
    status_code = 401
    code = "UNAUTHORIZED"


class ForbiddenError(AppError):
    status_code = 403
    code = "FORBIDDEN"


class SecurityBoundaryError(AppError):
    status_code = 403
    code = "SECURITY_BOUNDARY_VIOLATION"


class RateLimitError(AppError):
    status_code = 429
    code = "RATE_LIMITED"
