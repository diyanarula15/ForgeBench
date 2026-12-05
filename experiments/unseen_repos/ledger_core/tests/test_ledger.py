from __future__ import annotations

import pytest
from ledger_core.accounts import Account, AccountRegistry
from ledger_core.errors import AccountError, EntryBalanceError
from ledger_core.journal import JournalService, PostingLine


def test_balanced_posting_and_account_balances() -> None:
    reg = AccountRegistry()
    reg.register(Account("1000", "Cash", "ASSET"))
    reg.register(Account("4000", "Sales", "REVENUE"))
    svc = JournalService(reg)

    entry = svc.post(
        "Cash sale",
        [PostingLine("1000", debit_cents=2500), PostingLine("4000", credit_cents=2500)],
    )
    assert entry.entry_id == "JE-00001"
    assert svc.balance_cents("1000") == 2500
    assert svc.balance_cents("4000") == -2500


def test_unbalanced_and_unknown_account_rejected() -> None:
    reg = AccountRegistry()
    reg.register(Account("1000", "Cash", "ASSET"))
    svc = JournalService(reg)
    with pytest.raises(EntryBalanceError):
        svc.post(
            "Bad", [PostingLine("1000", debit_cents=100), PostingLine("1000", credit_cents=50)]
        )
    with pytest.raises(AccountError):
        reg.get("9999")
