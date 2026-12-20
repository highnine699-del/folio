"""Typed errors shared by services and engines.

Every error carries a plain-language message and a retryable flag. UI code
shows ``message`` and never a stack trace.
"""

from __future__ import annotations


class FolioError(Exception):
    """Base error with a plain-language message."""

    def __init__(self, message: str, *, retryable: bool = False, detail: str | None = None):
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.detail = detail


class ValidationError(FolioError):
    """The input is not acceptable. The user must change it."""


class PermissionDenied(FolioError):
    """The current role is not allowed to do this."""


class AuthenticationError(FolioError):
    """Sign-in failed."""


class AccountLocked(AuthenticationError):
    """Too many wrong PIN attempts. Signed out for a while."""


class NotFoundError(FolioError):
    """The requested record does not exist."""


class JobCancelled(FolioError):
    """The job was cancelled. Nothing was deleted."""
