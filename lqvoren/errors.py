"""Errors the HTTP layer turns into answers."""
from __future__ import annotations


class UserError(Exception):
    """A refusal the UI shows as is; `details` carries field errors."""

    def __init__(self, message: str, details: list | None = None, status: int = 400):
        super().__init__(message)
        self.details = details or []
        self.status = status

