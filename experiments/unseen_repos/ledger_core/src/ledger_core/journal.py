"""Double-entry journal posting and balance calculation."""

from __future__ import annotations

from dataclasses import dataclass

from ledger_core.accounts import AccountRegistry
from ledger_core.errors import EntryBalanceError


@dataclass(frozen=True)
class PostingLine:
    account_code: str
    debit_cents: int = 0
    credit_cents: int = 0


@dataclass(frozen=True)
class JournalEntry:
    entry_id: str
    memo: str
    lines: tuple[PostingLine, ...]


class JournalService:
    """Records balanced double-entry transactions and computes account balances."""

    def __init__(self, accounts: AccountRegistry) -> None:
        self.accounts = accounts
        self._entries: list[JournalEntry] = []
        self._seq = 0

    def post(self, memo: str, lines: list[PostingLine]) -> JournalEntry:
        if len(lines) < 2:
            raise EntryBalanceError("Journal entry requires at least two lines")
        total_debit = 0
        total_credit = 0
        normalized_lines: list[PostingLine] = []
        for line in lines:
            acct = self.accounts.get(line.account_code)
            if line.debit_cents < 0 or line.credit_cents < 0:
                raise EntryBalanceError("Debit and credit amounts must be non-negative")
            if (line.debit_cents == 0 and line.credit_cents == 0) or (
                line.debit_cents > 0 and line.credit_cents > 0
            ):
                raise EntryBalanceError(
                    "Each posting line must specify exactly one of debit or credit"
                )
            total_debit += line.debit_cents
            total_credit += line.credit_cents
            normalized_lines.append(
                PostingLine(
                    account_code=acct.code,
                    debit_cents=line.debit_cents,
                    credit_cents=line.credit_cents,
                )
            )
        if total_debit != total_credit:
            raise EntryBalanceError(
                f"Unbalanced entry: debits={total_debit} != credits={total_credit}"
            )
        self._seq += 1
        entry = JournalEntry(
            entry_id=f"JE-{self._seq:05d}",
            memo=memo.strip(),
            lines=tuple(normalized_lines),
        )
        self._entries.append(entry)
        return entry

    def balance_cents(self, account_code: str) -> int:
        acct = self.accounts.get(account_code)
        total = 0
        for entry in self._entries:
            for line in entry.lines:
                if line.account_code == acct.code:
                    total += line.debit_cents - line.credit_cents
        return total

    def list_entries(self) -> list[JournalEntry]:
        return list(self._entries)
