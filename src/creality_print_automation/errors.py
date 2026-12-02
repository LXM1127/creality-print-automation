"""Typed failures used by the CLI and workflow."""

from __future__ import annotations

from typing import Any


class CrprintError(Exception):
    """An expected, structured application error."""

    def __init__(
        self,
        code: str,
        message: str,
        exit_code: int = 1,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.details = details or {}

    def __str__(self) -> str:
        return self.message

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": "error",
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


class RiskConfirmationRequired(CrprintError):
    """Raised when exact user acknowledgement is required before a write."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("risk_confirmation_required", message, 2, details)


class ValidationBlocked(CrprintError):
    """Raised when hard validation prevents a usable artifact."""


class EnvironmentProblem(CrprintError):
    """Raised when the Creality Print runtime cannot be used."""

