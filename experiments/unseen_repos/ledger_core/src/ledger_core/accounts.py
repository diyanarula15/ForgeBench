"""Account model and chart-of-accounts registry."""

from __future__ import annotations

from dataclasses import dataclass

from ledger_core.errors import AccountError

VALID_ACCOUNT_TYPES = frozenset({"ASSET", "LIABILITY", "EQUITY", "REVENUE", "EXPENSE"})


@dataclass(frozen=True)
class Account:
    code: str
    name: str
    account_type: str
    currency: str = "USD"


class AccountRegistry:
    """Tracks registered ledger accounts by unique code."""

    def __init__(self) -> None:
        self._accounts: dict[str, Account] = {}

    def register(self, account: Account) -> Account:
        code = account.code.strip().upper()
        if not code:
            raise AccountError("Account code must not be empty")
        if account.account_type not in VALID_ACCOUNT_TYPES:
            raise AccountError(f"Unsupported account type: {account.account_type}")
        if code in self._accounts:
            raise AccountError(f"Duplicate account code: {code}")
        stored = Account(
            code=code,
            name=account.name.strip(),
            account_type=account.account_type,
            currency=account.currency.strip().upper(),
        )
        self._accounts[code] = stored
        return stored

    def get(self, code: str) -> Account:
        normalized = code.strip().upper()
        if normalized not in self._accounts:
            raise AccountError(f"Unknown account: {normalized}")
        return self._accounts[normalized]

    def list_accounts(self) -> list[Account]:
        return [self._accounts[k] for k in sorted(self._accounts)]
