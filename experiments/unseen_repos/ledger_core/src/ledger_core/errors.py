"""Domain errors for double-entry ledger operations."""

from __future__ import annotations


class LedgerError(Exception):
    """Base error for ledger domain failures."""


class AccountError(LedgerError):
    """Raised for unknown, duplicate, or invalid account operations."""


class EntryBalanceError(LedgerError):
    """Raised when a journal entry fails double-entry invariants."""
