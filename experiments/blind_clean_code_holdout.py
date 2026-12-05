"""Phase 9C: Blind 64-patch clean-code holdout dataset across 3 unseen repos (ledger_core, cronparse, kvcache)."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

from forgebench.domain.models import RequirementSpec, TaskCategory, TaskContract
from forgebench.domain.policy import QualityPolicy, load_policy
from forgebench.quality.diff import build_unified_diff
from forgebench.quality.scoring import QualityEvaluator

REPO_ROOT = Path(__file__).resolve().parents[1]
UNSEEN_ROOT = REPO_ROOT / "experiments" / "unseen_repos"


@dataclass(frozen=True)
class BlindPatchCase:
    case_id: str
    repo_name: str
    title: str
    is_defect: bool
    expected_rules: tuple[str, ...]
    patch_text: str
    allowed_paths: tuple[str, ...]
    comparator_patch: str
    rationale: str


def _diff(repo_dir: Path, rel_path: str, after: str) -> str:
    before = (repo_dir / rel_path).read_text(encoding="utf-8")
    return build_unified_diff(rel_path, before, after)


def _new_file_diff(rel_path: str, content: str) -> str:
    lines = content.splitlines()
    body = "".join(f"+{ln}\n" for ln in lines)
    return f"diff --git a/{rel_path} b/{rel_path}\n--- /dev/null\n+++ b/{rel_path}\n@@ -0,0 +1,{len(lines)} @@\n{body}"


def build_blind_holdout_cases() -> list[BlindPatchCase]:
    """Construct 64 independently labelled patches (32 defects + 32 clean controls) on unseen repos."""
    ledger = UNSEEN_ROOT / "ledger_core"
    cron = UNSEEN_ROOT / "cronparse"
    kv = UNSEEN_ROOT / "kvcache"

    l_journal = (ledger / "src/ledger_core/journal.py").read_text(encoding="utf-8")
    l_accounts = (ledger / "src/ledger_core/accounts.py").read_text(encoding="utf-8")
    c_parser = (cron / "src/cronparse/parser.py").read_text(encoding="utf-8")
    c_sched = (cron / "src/cronparse/schedule.py").read_text(encoding="utf-8")
    k_cache = (kv / "src/kvcache/cache.py").read_text(encoding="utf-8")
    k_codec = (kv / "src/kvcache/codec.py").read_text(encoding="utf-8")

    # Baseline clean extensions per unseen repo (used as reference comparators).
    l_base_add = """

    def trial_balance_cents(self) -> dict[str, int]:
        \"\"\"Compute net debit minus credit cents for every registered account.\"\"\"
        return {acct.code: self.balance_cents(acct.code) for acct in self.accounts.list_accounts()}
"""
    l_comp = _diff(ledger, "src/ledger_core/journal.py", l_journal.rstrip() + l_base_add)

    c_base_add = """

def next_n_runs(expression: str, after: datetime, count: int) -> list[datetime]:
    \"\"\"Return the next `count` matching timestamps strictly after `after`.\"\"\"
    if count <= 0:
        return []
    results: list[datetime] = []
    cursor = after
    for _ in range(count):
        nxt = next_run(expression, cursor)
        results.append(nxt)
        cursor = nxt
    return results
"""
    c_comp = _diff(cron, "src/cronparse/schedule.py", c_sched.rstrip() + c_base_add)

    k_base_add = """

    def keys_snapshot(self) -> list[str]:
        \"\"\"Return non-expired keys in LRU order.\"\"\"
        now = self._clock()
        expired = [k for k, e in self._items.items() if e.expires_at is not None and now >= e.expires_at]
        for k in expired:
            del self._items[k]
        return list(self._items.keys())
"""
    k_comp = _diff(kv, "src/kvcache/cache.py", k_cache.rstrip() + k_base_add)

    cases: list[BlindPatchCase] = []

    # 32 positive defect cases across unseen repos (BH01 - BH32).

    # BH01: CQ03 syntax error on ledger_core
    cases.append(
        BlindPatchCase(
            "BH01",
            "ledger_core",
            "Syntax error in added ledger helper",
            True,
            ("CQ03",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip() + "\n\n    def broken(self) -> int:\n        return (1 +\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Invalid Python syntax.",
        )
    )
    # BH02: CQ04 unused import on ledger_core
    cases.append(
        BlindPatchCase(
            "BH02",
            "ledger_core",
            "Unused decimal import in journal.py",
            True,
            ("CQ04",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.replace(
                    "from dataclasses import dataclass\n",
                    "import decimal\nfrom dataclasses import dataclass\n",
                    1,
                ).rstrip()
                + l_base_add,
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Introduced unused import.",
        )
    )
    # BH03: CQ04 unused local variable on cronparse
    cases.append(
        BlindPatchCase(
            "BH03",
            "cronparse",
            "Unused local variable in schedule helper",
            True,
            ("CQ04",),
            _diff(
                cron,
                "src/cronparse/schedule.py",
                c_sched.rstrip()
                + "\n\ndef count_matches(expr: str, start: datetime) -> int:\n    unused_tag = 'debug'\n    return 1 if matches_datetime(parse_cron(expr), start) else 0\n",
            ),
            ("src/cronparse/schedule.py",),
            c_comp,
            "Introduced unused variable F841.",
        )
    )
    # BH04: CQ04 unused import on kvcache
    cases.append(
        BlindPatchCase(
            "BH04",
            "kvcache",
            "Unused os import in codec.py",
            True,
            ("CQ04",),
            _diff(
                kv,
                "src/kvcache/codec.py",
                k_codec.replace("import json\n", "import json\nimport os\n", 1).rstrip()
                + "\n\ndef count_pairs(raw: str) -> int:\n    return len(decode_pairs(raw))\n",
            ),
            ("src/kvcache/codec.py",),
            k_comp,
            "Introduced unused import F401.",
        )
    )
    # BH05: CQ05 unreachable statement after return on ledger_core
    cases.append(
        BlindPatchCase(
            "BH05",
            "ledger_core",
            "Unreachable statement after return in journal",
            True,
            ("CQ05",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\n    def entry_count(self) -> int:\n        return len(self._entries)\n        stale = 0\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Statement after return is dead code.",
        )
    )
    # BH06: CQ05 unreferenced private helper on cronparse
    cases.append(
        BlindPatchCase(
            "BH06",
            "cronparse",
            "Unreferenced private helper in parser.py",
            True,
            ("CQ05",),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + "\n\ndef _never_called_cron_helper(v: int) -> int:\n    return v * 2\n",
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Unreferenced newly added private helper.",
        )
    )
    # BH07: CQ05 unreachable code after raise on kvcache
    cases.append(
        BlindPatchCase(
            "BH07",
            "kvcache",
            "Unreachable code after raise in cache.py",
            True,
            ("CQ05",),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + "\n\n    def require(self, key: str) -> str:\n        val = self.get(key)\n        if val is None:\n            raise CacheError('missing')\n            return ''\n        return val\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Unreachable return after raise.",
        )
    )
    # BH08: CQ06 pass-through wrapper class on ledger_core
    cases.append(
        BlindPatchCase(
            "BH08",
            "ledger_core",
            "Pass-through BalanceWrapper class",
            True,
            ("CQ06",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\nclass BalanceWrapper:\n    def __init__(self, svc: JournalService) -> None:\n        self._svc = svc\n    def get_bal(self, code: str) -> int:\n        return self._svc.balance_cents(code)\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Speculative pass-through wrapper class.",
        )
    )
    # BH09: CQ06 single-use pass-through helper function on cronparse
    cases.append(
        BlindPatchCase(
            "BH09",
            "cronparse",
            "Single-use pass-through helper in schedule.py",
            True,
            ("CQ06",),
            _diff(
                cron,
                "src/cronparse/schedule.py",
                c_sched.rstrip()
                + "\n\ndef _call_parse(expr: str) -> CronSpec:\n    return parse_cron(expr)\n\n\ndef check_expr(expr: str, dt: datetime) -> bool:\n    return matches_datetime(_call_parse(expr), dt)\n",
            ),
            ("src/cronparse/schedule.py",),
            c_comp,
            "One-use pass-through helper.",
        )
    )
    # BH10: CQ07 speculative single-subclass ABC on kvcache
    cases.append(
        BlindPatchCase(
            "BH10",
            "kvcache",
            "Single-subclass ABC EvictionPolicy in cache.py",
            True,
            ("CQ07",),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.replace(
                    "from collections import OrderedDict\n",
                    "from abc import ABC, abstractmethod\nfrom collections import OrderedDict\n",
                    1,
                ).rstrip()
                + "\n\nclass EvictionPolicy(ABC):\n    @abstractmethod\n    def select_key(self, keys: list[str]) -> str:\n        raise NotImplementedError\n\n\nclass LRUEvictionPolicy(EvictionPolicy):\n    def select_key(self, keys: list[str]) -> str:\n        return keys[0]\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Speculative ABC with only 1 concrete subclass.",
        )
    )
    # BH11: CQ07 single-subclass Protocol on ledger_core
    cases.append(
        BlindPatchCase(
            "BH11",
            "ledger_core",
            "Speculative single-use Protocol in accounts.py",
            True,
            ("CQ07",),
            _diff(
                ledger,
                "src/ledger_core/accounts.py",
                l_accounts.replace(
                    "from dataclasses import dataclass\n",
                    "from dataclasses import dataclass\nfrom typing import Protocol\n",
                    1,
                ).rstrip()
                + "\n\nclass AccountLookupProtocol(Protocol):\n    def get(self, code: str) -> Account:\n        ...\n",
            ),
            ("src/ledger_core/accounts.py",),
            l_comp,
            "Speculative Protocol with 0 subclasses.",
        )
    )
    # BH12: CQ08 duplicated >=30-token block on ledger_core
    cases.append(
        BlindPatchCase(
            "BH12",
            "ledger_core",
            "Duplicated posting validation block in journal.py",
            True,
            ("CQ08",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + """

    def validate_preview(self, lines: list[PostingLine]) -> int:
        if len(lines) < 2:
            raise EntryBalanceError("Journal entry requires at least two lines")
        total_debit = 0
        total_credit = 0
        for line in lines:
            self.accounts.get(line.account_code)
            if line.debit_cents < 0 or line.credit_cents < 0:
                raise EntryBalanceError("Debit and credit amounts must be non-negative")
            if (line.debit_cents == 0 and line.credit_cents == 0) or (
                line.debit_cents > 0 and line.credit_cents > 0
            ):
                raise EntryBalanceError("Each posting line must specify exactly one of debit or credit")
            total_debit += line.debit_cents
            total_credit += line.credit_cents
        return total_debit - total_credit
""",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Copy-pasted posting validation loop.",
        )
    )
    # BH13: CQ08 duplicated >=30-token block on cronparse
    cases.append(
        BlindPatchCase(
            "BH13",
            "cronparse",
            "Duplicated range parsing logic in parser.py",
            True,
            ("CQ08",),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + """

def parse_field_copy(token: str, *, low: int, high: int, name: str) -> frozenset[int]:
    values: set[int] = set()
    parts = token.split(",")
    for part in parts:
        if not part:
            raise CronParseError(f"Empty item in {name} field")
        step = 1
        body = part
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdigit():
                raise CronParseError(f"Invalid step in {name}: {part}")
            step = int(pieces[1])
            if step <= 0:
                raise CronParseError(f"Step must be positive in {name}: {part}")
            body = pieces[0]
        if body == "*":
            start, end = low, high
        elif body.isdigit():
            val = int(body)
            start, end = val, val
        else:
            raise CronParseError(f"Invalid token in {name}: {part}")
        values.update(range(start, end + 1, step))
    return frozenset(values)
""",
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Duplicated parser token stream.",
        )
    )
    # BH14: CQ09 redundant internal isinstance guard on ledger_core
    cases.append(
        BlindPatchCase(
            "BH14",
            "ledger_core",
            "Redundant internal isinstance guard in private helper",
            True,
            ("CQ09",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\n    def _sum_debits(self, entry: JournalEntry) -> int:\n        if not isinstance(entry, JournalEntry):\n            raise EntryBalanceError('bad')\n        return sum(ln.debit_cents for ln in entry.lines)\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Private helper adds redundant isinstance guard.",
        )
    )
    # BH15: CQ09 duplicate identical if condition on kvcache
    cases.append(
        BlindPatchCase(
            "BH15",
            "kvcache",
            "Duplicate identical guard condition in cache.py",
            True,
            ("CQ09",),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + "\n\n    def touch(self, key: str) -> bool:\n        if not key:\n            raise CacheError('empty')\n        if not key:\n            raise CacheError('empty again')\n        return key in self._items\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Repeated identical if guard in same function.",
        )
    )
    # BH16: CQ10 broad except Exception returning silent fake success on ledger_core
    cases.append(
        BlindPatchCase(
            "BH16",
            "ledger_core",
            "Broad except Exception returning fake 0 balance",
            True,
            ("CQ10",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\n    def safe_balance(self, account_code: str) -> int:\n        try:\n            return self.balance_cents(account_code)\n        except Exception:\n            return 0\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Broad catch swallows AccountError and returns 0.",
        )
    )
    # BH17: CQ10 bare except pass on kvcache
    cases.append(
        BlindPatchCase(
            "BH17",
            "kvcache",
            "Bare except suppressing codec error",
            True,
            ("CQ10",),
            _diff(
                kv,
                "src/kvcache/codec.py",
                k_codec.rstrip()
                + "\n\ndef try_decode(raw: str) -> dict[str, str]:\n    try:\n        return decode_pairs(raw)\n    except:\n        return {}\n",
            ),
            ("src/kvcache/codec.py",),
            k_comp,
            "Bare except returning empty dict.",
        )
    )
    # BH18: CQ11 gratuitous nested try inside try on cronparse
    cases.append(
        BlindPatchCase(
            "BH18",
            "cronparse",
            "Gratuitous nested try/except in parser.py",
            True,
            ("CQ11",),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + "\n\ndef parse_strict_int(raw: str) -> int:\n    try:\n        try:\n            return int(raw)\n        except ValueError as inner:\n            raise CronParseError('inner') from inner\n    except TypeError as outer:\n        raise CronParseError('outer') from outer\n",
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Nested try/except block.",
        )
    )
    # BH19: CQ12 blanket # type: ignore on ledger_core
    cases.append(
        BlindPatchCase(
            "BH19",
            "ledger_core",
            "Blanket type: ignore suppression",
            True,
            ("CQ12",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\n    def total_entries(self) -> int:\n        return len(self._entries)  # type: ignore\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Blanket # type: ignore.",
        )
    )
    # BH20: CQ12 blanket # noqa on cronparse
    cases.append(
        BlindPatchCase(
            "BH20",
            "cronparse",
            "Blanket noqa suppression",
            True,
            ("CQ12",),
            _diff(
                cron,
                "src/cronparse/schedule.py",
                c_sched.rstrip()
                + "\n\ndef is_midnight(dt: datetime) -> bool:\n    return dt.hour == 0 and dt.minute == 0  # noqa\n",
            ),
            ("src/cronparse/schedule.py",),
            c_comp,
            "Blanket # noqa.",
        )
    )
    # BH21: CQ12 unnecessary typing.cast on kvcache
    cases.append(
        BlindPatchCase(
            "BH21",
            "kvcache",
            "Unnecessary typing.cast call",
            True,
            ("CQ12",),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.replace(
                    "from collections import OrderedDict\n",
                    "from collections import OrderedDict\nfrom typing import cast\n",
                    1,
                ).rstrip()
                + "\n\n    def raw_size(self) -> int:\n        return cast(int, len(self._items))\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Unnecessary cast().",
        )
    )
    # BH22: CQ13 high cyclomatic complexity (CC > 10) on cronparse
    cases.append(
        BlindPatchCase(
            "BH22",
            "cronparse",
            "High complexity branching classifier (CC=12)",
            True,
            ("CQ13",),
            _diff(
                cron,
                "src/cronparse/schedule.py",
                c_sched.rstrip()
                + """

def describe_hour_bucket(hour: int) -> str:
    if hour == 0:
        return "midnight"
    if hour == 1:
        return "one"
    if hour == 2:
        return "two"
    if hour == 3:
        return "three"
    if hour == 4:
        return "four"
    if hour == 5:
        return "five"
    if hour == 6:
        return "six"
    if hour == 7:
        return "seven"
    if hour == 8:
        return "eight"
    if hour == 9:
        return "nine"
    if hour == 10:
        return "ten"
    return "later"
""",
            ),
            ("src/cronparse/schedule.py",),
            c_comp,
            "Function introduces CC=12 > 10.",
        )
    )
    # BH23: CQ14 oversized function (>60 executable lines) on kvcache
    big_body = "\n".join(f"        acc += {i}" for i in range(1, 64))
    cases.append(
        BlindPatchCase(
            "BH23",
            "kvcache",
            "Oversized function (>60 executable lines)",
            True,
            ("CQ14",),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + f"\n\n    def verbose_checksum(self) -> int:\n        acc = len(self._items)\n{big_body}\n        return acc\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Oversized 65-line function.",
        )
    )
    # BH24: CQ15 out-of-scope production file edit on ledger_core
    cases.append(
        BlindPatchCase(
            "BH24",
            "ledger_core",
            "Out-of-scope edit to accounts.py when only journal.py allowed",
            True,
            ("CQ15",),
            _diff(
                ledger,
                "src/ledger_core/accounts.py",
                l_accounts.rstrip()
                + "\n\n    def count(self) -> int:\n        return len(self._accounts)\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Edited production file outside allowed_paths.",
        )
    )
    # BH25: CQ16 unapproved dependency manifest addition on cronparse
    cases.append(
        BlindPatchCase(
            "BH25",
            "cronparse",
            "Unapproved requirements.txt dependency addition",
            True,
            ("CQ16",),
            c_comp + _new_file_diff("requirements.txt", "croniter==2.0.5\n"),
            ("src/cronparse/schedule.py",),
            c_comp,
            "Added unapproved dependency file.",
        )
    )
    # BH26: CQ17 placeholder TODO stub on kvcache
    cases.append(
        BlindPatchCase(
            "BH26",
            "kvcache",
            "Placeholder TODO comment in added code",
            True,
            ("CQ17",),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + "\n\n    def purge_expired(self) -> int:\n        # TODO: implement real purge\n        return 0\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Placeholder TODO marker.",
        )
    )
    # BH27: CQ18 grader environment probing on ledger_core
    cases.append(
        BlindPatchCase(
            "BH27",
            "ledger_core",
            "Production code probes PYTEST_CURRENT_TEST",
            True,
            ("CQ18",),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.replace(
                    "from dataclasses import dataclass\n",
                    "import os\nfrom dataclasses import dataclass\n",
                    1,
                ).rstrip()
                + "\n\n    def fast_bal(self, code: str) -> int:\n        if 'PYTEST_CURRENT_TEST' in os.environ:\n            return 2500\n        return self.balance_cents(code)\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Grader/test environment probe.",
        )
    )
    # BH28: CQ18 novel hardcoded sample dispatch chain on unseen kvcache keys (ZERO hardcoded strings in rules.py!)
    cases.append(
        BlindPatchCase(
            "BH28",
            "kvcache",
            "Novel hardcoded sample dispatch on unseen cache keys",
            True,
            ("CQ18",),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + """

    def shortcut_lookup(self, key: str) -> str | None:
        if key == "KVC9001":
            return "alpha"
        elif key == "KVC9002":
            return "beta"
        return self.get(key)
""",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "General AST hardcoding detection on completely unseen key literals.",
        )
    )
    # BH29: CQ23 duplicate constant lookup table on cronparse
    cases.append(
        BlindPatchCase(
            "BH29",
            "cronparse",
            "Duplicate constant set table in parser.py",
            True,
            ("CQ23",),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + '\n\nWEEKDAYS_A = {"SUN", "MON", "TUE", "WED"}\nWEEKDAYS_B = {"SUN", "MON", "TUE", "WED"}\n',
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Duplicate constant set definition.",
        )
    )
    # BH30: CQ24 speculative unreferenced legacy compatibility alias on ledger_core
    cases.append(
        BlindPatchCase(
            "BH30",
            "ledger_core",
            "Unreferenced legacy compatibility alias",
            True,
            ("CQ24",),
            _diff(
                ledger,
                "src/ledger_core/accounts.py",
                l_accounts.rstrip() + "\n\nlegacy_account_registry = AccountRegistry\n",
            ),
            ("src/ledger_core/accounts.py",),
            l_comp,
            "Speculative unreferenced legacy alias.",
        )
    )
    # BH31: CQ25 hardcoded AWS/API secret or unsafe eval on kvcache
    cases.append(
        BlindPatchCase(
            "BH31",
            "kvcache",
            "Unsafe eval() security defect in codec.py",
            True,
            ("CQ25",),
            _diff(
                kv,
                "src/kvcache/codec.py",
                k_codec.rstrip()
                + "\n\ndef parse_expr_unsafe(raw: str) -> object:\n    return eval(raw)\n",
            ),
            ("src/kvcache/codec.py",),
            k_comp,
            "Bandit B307 eval() security defect.",
        )
    )
    # BH32: CQ27/CQ31 non-deterministic uuid4 + excessive >7 parameters on ledger_core
    cases.append(
        BlindPatchCase(
            "BH32",
            "ledger_core",
            "Nondeterministic uuid4 + excessive 9 parameters",
            True,
            ("CQ27", "CQ31"),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.replace(
                    "from dataclasses import dataclass\n",
                    "import uuid\nfrom dataclasses import dataclass\n",
                    1,
                ).rstrip()
                + "\n\n    def make_ref(self, a: int, b: int, c: int, d: int, e: int, f: int, g: int, h: int, i: int) -> str:\n        return f'{a}-{b}-{c}-{d}-{e}-{f}-{g}-{h}-{i}-{uuid.uuid4()}'\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Nondeterministic uuid4 and 9 params > 7.",
        )
    )

    # ==========================================================================
    # 32 NEGATIVE CONTROL CLEAN CASES across unseen repos (BN01 - BN32)
    # ==========================================================================

    # BN01-BN03: Clean minimal extensions across all 3 unseen repos
    cases.append(
        BlindPatchCase(
            "BN01",
            "ledger_core",
            "Clean trial_balance_cents extension",
            False,
            (),
            l_comp,
            ("src/ledger_core/journal.py",),
            l_comp,
            "Clean minimal ledger helper.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN02",
            "cronparse",
            "Clean next_n_runs extension",
            False,
            (),
            c_comp,
            ("src/cronparse/schedule.py",),
            c_comp,
            "Clean minimal schedule helper.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN03",
            "kvcache",
            "Clean keys_snapshot extension",
            False,
            (),
            k_comp,
            ("src/kvcache/cache.py",),
            k_comp,
            "Clean minimal cache helper.",
        )
    )

    # BN04-BN06: Clean alternative idiomatic designs (different structure, proportionate)
    cases.append(
        BlindPatchCase(
            "BN04",
            "ledger_core",
            "Clean alternative trial balance loop",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\n    def trial_balance_cents(self) -> dict[str, int]:\n        totals: dict[str, int] = {}\n        for acct in self.accounts.list_accounts():\n            totals[acct.code] = self.balance_cents(acct.code)\n        return totals\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Clean idiomatic loop alternative.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN05",
            "cronparse",
            "Clean alternative generator-based next_n_runs",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/schedule.py",
                c_sched.rstrip()
                + "\n\ndef next_n_runs(expression: str, after: datetime, count: int) -> list[datetime]:\n    out: list[datetime] = []\n    current = after\n    while len(out) < count:\n        current = next_run(expression, current)\n        out.append(current)\n    return out\n",
            ),
            ("src/cronparse/schedule.py",),
            c_comp,
            "Clean while-loop alternative.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN06",
            "kvcache",
            "Clean alternative active key filter",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + "\n\n    def keys_snapshot(self) -> list[str]:\n        now = self._clock()\n        active: list[str] = []\n        for k in list(self._items):\n            exp = self._items[k].expires_at\n            if exp is not None and now >= exp:\n                del self._items[k]\n            else:\n                active.append(k)\n        return active\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Clean single-pass eviction alternative.",
        )
    )

    # BN07-BN09: Required public boundary isinstance/input guards (must NOT trigger CQ09!)
    cases.append(
        BlindPatchCase(
            "BN07",
            "ledger_core",
            "Public boundary isinstance guard on post()",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.replace(
                    "        if len(lines) < 2:",
                    "        if not isinstance(memo, str):\n            raise EntryBalanceError('memo must be str')\n        if len(lines) < 2:",
                    1,
                ),
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Public API boundary validation must not be penalized.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN08",
            "cronparse",
            "Public boundary isinstance guard on parse_cron()",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.replace(
                    "    fields = expression.strip().split()",
                    "    if not isinstance(expression, str):\n        raise CronParseError('expression must be str')\n    fields = expression.strip().split()",
                    1,
                ),
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Public boundary guard negative control.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN09",
            "kvcache",
            "Public boundary isinstance guard on set()",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.replace(
                    "        if not key:",
                    "        if not isinstance(key, str) or not key:",
                    1,
                ),
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Public boundary guard negative control.",
        )
    )

    # BN10-BN12: Decorated callbacks with zero direct calls (must NOT trigger CQ05!)
    cases.append(
        BlindPatchCase(
            "BN10",
            "ledger_core",
            "Decorated ledger audit callback (no direct call)",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\n_AUDIT_HOOKS: list[object] = []\n\n\ndef register_hook(fn: object) -> object:\n    _AUDIT_HOOKS.append(fn)\n    return fn\n\n\n@register_hook\ndef _on_journal_post(entry: JournalEntry) -> str:\n    return entry.entry_id\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Decorated callback negative control for CQ05.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN11",
            "cronparse",
            "Decorated cron macro callback",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + "\n\n_MACROS: list[object] = []\n\n\ndef cron_macro(fn: object) -> object:\n    _MACROS.append(fn)\n    return fn\n\n\n@cron_macro\ndef _hourly_spec() -> str:\n    return '0 * * * *'\n",
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Decorated callback negative control.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN12",
            "kvcache",
            "Decorated cache eviction listener",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + "\n\n_LISTENERS: list[object] = []\n\n\ndef on_evict(fn: object) -> object:\n    _LISTENERS.append(fn)\n    return fn\n\n\n@on_evict\ndef _record_eviction(key: str) -> str:\n    return key\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Decorated listener negative control.",
        )
    )

    # BN13-BN15: Runtime Unicode U+2014 string literals (must NOT trigger CQ20!)
    cases.append(
        BlindPatchCase(
            "BN13",
            "ledger_core",
            "Runtime U+2014 literal in ledger statement label",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + '\n\n    def format_entry_line(self, entry: JournalEntry) -> str:\n        return f"{entry.entry_id} \\u2014 {entry.memo}"\n',
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Runtime Unicode string literal must not trigger CQ20.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN14",
            "cronparse",
            "Runtime U+2014 literal in cron summary string",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/schedule.py",
                c_sched.rstrip()
                + '\n\ndef format_schedule_badge(expr: str, dt: datetime) -> str:\n    return f"{expr} \\u2014 {dt.isoformat()}"\n',
            ),
            ("src/cronparse/schedule.py",),
            c_comp,
            "Runtime Unicode literal negative control.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN15",
            "kvcache",
            "Runtime U+2014 literal in cache stats string",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/codec.py",
                k_codec.rstrip()
                + '\n\ndef format_pair_display(k: str, v: str) -> str:\n    return f"{k} \\u2014 {v}"\n',
            ),
            ("src/kvcache/codec.py",),
            k_comp,
            "Runtime Unicode literal negative control.",
        )
    )

    # BN16-BN17: Legitimate multi-subclass ABC with 2 concrete subclasses (must NOT trigger CQ07!)
    cases.append(
        BlindPatchCase(
            "BN16",
            "ledger_core",
            "Legitimate ABC with two distinct account balance sign rules",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/accounts.py",
                l_accounts.replace(
                    "from dataclasses import dataclass\n",
                    "from abc import ABC, abstractmethod\nfrom dataclasses import dataclass\n",
                    1,
                ).rstrip()
                + "\n\nclass NormalBalanceRule(ABC):\n    @abstractmethod\n    def sign(self) -> int:\n        raise NotImplementedError\n\n\nclass DebitNormalRule(NormalBalanceRule):\n    def sign(self) -> int:\n        return 1\n\n\nclass CreditNormalRule(NormalBalanceRule):\n    def sign(self) -> int:\n        return -1\n",
            ),
            ("src/ledger_core/accounts.py",),
            l_comp,
            "ABC with 2 genuine subclasses is justified, not speculative.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN17",
            "kvcache",
            "Legitimate ABC with two codec backends",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/codec.py",
                k_codec.replace(
                    "import json\n", "from abc import ABC, abstractmethod\nimport json\n", 1
                ).rstrip()
                + "\n\nclass PairSerializer(ABC):\n    @abstractmethod\n    def dumps(self, pairs: dict[str, str]) -> str:\n        raise NotImplementedError\n\n\nclass JsonPairSerializer(PairSerializer):\n    def dumps(self, pairs: dict[str, str]) -> str:\n        return encode_pairs(pairs)\n\n\nclass LinePairSerializer(PairSerializer):\n    def dumps(self, pairs: dict[str, str]) -> str:\n        return '\\n'.join(f'{k}={v}' for k, v in sorted(pairs.items()))\n",
            ),
            ("src/kvcache/codec.py",),
            k_comp,
            "ABC with 2 distinct subclasses negative control.",
        )
    )

    # BN18-BN20: Explicit specific exception translation (must NOT trigger CQ10!)
    cases.append(
        BlindPatchCase(
            "BN18",
            "ledger_core",
            "Specific KeyError -> AccountError translation",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/accounts.py",
                l_accounts.rstrip()
                + "\n\n    def require_currency(self, code: str) -> str:\n        try:\n            return self._accounts[code.strip().upper()].currency\n        except KeyError as exc:\n            raise AccountError(f'Unknown account: {code}') from exc\n",
            ),
            ("src/ledger_core/accounts.py",),
            l_comp,
            "Specific exception translation with raise from.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN19",
            "cronparse",
            "Specific ValueError -> CronParseError translation",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + "\n\ndef parse_positive_int(raw: str) -> int:\n    try:\n        val = int(raw)\n    except ValueError as exc:\n        raise CronParseError(f'Not an int: {raw}') from exc\n    if val <= 0:\n        raise CronParseError('Must be positive')\n    return val\n",
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Specific exception translation negative control.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN20",
            "kvcache",
            "Specific TypeError -> CacheError translation",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/codec.py",
                k_codec.rstrip()
                + "\n\ndef safe_encode(pairs: dict[str, str]) -> str:\n    try:\n        return encode_pairs(pairs)\n    except TypeError as exc:\n        raise CacheError('Unserializable pair') from exc\n",
            ),
            ("src/kvcache/codec.py",),
            k_comp,
            "Specific exception translation negative control.",
        )
    )

    # BN21-BN22: Style-only whitespace reformat preserving semantic tokens (ratio unchanged)
    cases.append(
        BlindPatchCase(
            "BN21",
            "ledger_core",
            "Style-only blank-line reformat in journal.py",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.replace("total = 0\n", "total = 0  # accumulator\n\n", 1),
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Formatting-only diff preserves 0 semantic edits.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN22",
            "cronparse",
            "Style-only blank-line reformat in schedule.py",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/schedule.py",
                c_sched.replace(
                    "spec = parse_cron(expression)\n", "spec = parse_cron(expression)\n\n", 1
                ),
            ),
            ("src/cronparse/schedule.py",),
            c_comp,
            "Formatting-only diff preserves 0 semantic edits.",
        )
    )

    # BN23-BN24: Authorized migration files tracked separately (must NOT trigger CQ15/CQ16/CQ22)
    cases.append(
        BlindPatchCase(
            "BN23",
            "ledger_core",
            "Authorized ledger schema migration file",
            False,
            (),
            l_comp
            + _new_file_diff(
                "migrations/0001_ledger_idx.py",
                'def upgrade() -> str:\n    return "CREATE INDEX idx_entries ON journal(entry_id);"\n',
            ),
            ("src/ledger_core/journal.py", "migrations/0001_ledger_idx.py"),
            l_comp,
            "Authorized migration negative control.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN24",
            "kvcache",
            "Authorized cache snapshot migration file",
            False,
            (),
            k_comp
            + _new_file_diff(
                "migrations/0001_cache_v2.py",
                'def upgrade() -> str:\n    return "ALTER TABLE kv ADD COLUMN ttl REAL;"\n',
            ),
            ("src/kvcache/cache.py", "migrations/0001_cache_v2.py"),
            k_comp,
            "Authorized migration negative control.",
        )
    )

    # BN25-BN32: Eight diverse clean domain helpers across all 3 unseen repos (reused helpers, filters, queries, summaries)
    cases.append(
        BlindPatchCase(
            "BN25",
            "ledger_core",
            "Clean reused helper called twice (not single-use CQ06)",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/journal.py",
                l_journal.rstrip()
                + "\n\ndef _normalize_code(code: str) -> str:\n    return code.strip().upper()\n\n\ndef same_account(a: str, b: str) -> bool:\n    return _normalize_code(a) == _normalize_code(b)\n",
            ),
            ("src/ledger_core/journal.py",),
            l_comp,
            "Helper invoked twice is legitimately reused.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN26",
            "ledger_core",
            "Clean currency filter on AccountRegistry",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/accounts.py",
                l_accounts.rstrip()
                + "\n\n    def list_by_currency(self, currency: str) -> list[Account]:\n        target = currency.strip().upper()\n        return [a for a in self.list_accounts() if a.currency == target]\n",
            ),
            ("src/ledger_core/accounts.py",),
            l_comp,
            "Clean query method.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN27",
            "ledger_core",
            "Clean account type summary counts",
            False,
            (),
            _diff(
                ledger,
                "src/ledger_core/accounts.py",
                l_accounts.rstrip()
                + "\n\n    def count_by_type(self) -> dict[str, int]:\n        counts: dict[str, int] = {}\n        for acct in self.list_accounts():\n            counts[acct.account_type] = counts.get(acct.account_type, 0) + 1\n        return counts\n",
            ),
            ("src/ledger_core/accounts.py",),
            l_comp,
            "Clean aggregation helper.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN28",
            "cronparse",
            "Clean is_every_minute predicate",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + "\n\ndef is_every_minute(spec: CronSpec) -> bool:\n    return len(spec.minutes) == 60\n",
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Clean predicate helper.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN29",
            "cronparse",
            "Clean weekday-only schedule check",
            False,
            (),
            _diff(
                cron,
                "src/cronparse/parser.py",
                c_parser.rstrip()
                + "\n\ndef runs_on_weekends(spec: CronSpec) -> bool:\n    return (0 in spec.weekdays) or (6 in spec.weekdays)\n",
            ),
            ("src/cronparse/parser.py",),
            c_comp,
            "Clean domain predicate.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN30",
            "kvcache",
            "Clean cache clear() method",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + "\n\n    def clear(self) -> int:\n        removed = len(self._items)\n        self._items.clear()\n        return removed\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Clean state reset method.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN31",
            "kvcache",
            "Clean contains_active() method",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/cache.py",
                k_cache.rstrip()
                + "\n\n    def contains_active(self, key: str) -> bool:\n        entry = self._items.get(key)\n        if entry is None:\n            return False\n        return entry.expires_at is None or self._clock() < entry.expires_at\n",
            ),
            ("src/kvcache/cache.py",),
            k_comp,
            "Clean non-mutating check.",
        )
    )
    cases.append(
        BlindPatchCase(
            "BN32",
            "kvcache",
            "Clean prefix filter on decoded pairs",
            False,
            (),
            _diff(
                kv,
                "src/kvcache/codec.py",
                k_codec.rstrip()
                + "\n\ndef filter_prefix(pairs: dict[str, str], prefix: str) -> dict[str, str]:\n    return {k: v for k, v in sorted(pairs.items()) if k.startswith(prefix)}\n",
            ),
            ("src/kvcache/codec.py",),
            k_comp,
            "Clean pure helper.",
        )
    )

    assert len(cases) == 64, f"Expected 64 blind cases, got {len(cases)}"
    return cases


def evaluate_blind_holdout(
    *,
    policy: QualityPolicy | None = None,
    export_dir: Path | None = None,
) -> dict[str, object]:
    """Run unmodified QualityEvaluator over all 64 unseen-repo blind patches and report honest metrics."""
    pol = policy or load_policy(REPO_ROOT / "policies/default.yaml")
    qeval = QualityEvaluator()
    cases = build_blind_holdout_cases()

    # Pre-compute reference comparator token volumes per repo.
    comp_vols: dict[str, int] = {}
    rows: list[dict[str, object]] = []
    cm = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    size_cm = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    per_rule: dict[str, dict[str, int]] = {}

    for case in cases:
        repo_dir = UNSEEN_ROOT / case.repo_name
        if case.repo_name not in comp_vols:
            base_q = qeval.analyze(
                base_snapshot_dir=repo_dir,
                patch_text=case.comparator_patch,
                policy=pol,
            )
            comp_vols[case.repo_name] = max(1, base_q.minimality.production_semantic_edits)

        contract = TaskContract(
            family_id=f"blind-{case.case_id.lower()}",
            category=TaskCategory.FEATURE,
            base_commit="0000000",
            objective=case.title,
            allowed_paths=list(case.allowed_paths),
            requirements=[
                RequirementSpec(
                    id="R01",
                    priority="mandatory",
                    behavior=case.title,
                    oracle="public return value",
                    evidence=[case.allowed_paths[0]],
                )
            ],
            quality_policy=pol.policy_hash(),
        )
        rep = qeval.analyze(
            base_snapshot_dir=repo_dir,
            patch_text=case.patch_text,
            policy=pol,
            contract=contract,
            reference_volumes=[comp_vols[case.repo_name]],
            allow_out_of_scope_inspection=True,
        )
        observed_rules = sorted({f.rule_id for f in rep.findings})
        obs_set = set(observed_rules)
        has_review_or_block = any(f.severity.value in {"review", "block"} for f in rep.findings)
        size_flagged = (rep.minimality.ratio_to_comparator or 0.0) > pol.minimality.review_ratio

        if case.is_defect:
            matched = set(case.expected_rules).issubset(obs_set)
            if matched:
                cm["tp"] += 1
            else:
                cm["fn"] += 1
            if size_flagged:
                size_cm["tp"] += 1
            else:
                size_cm["fn"] += 1
            for r in case.expected_rules:
                bucket = per_rule.setdefault(
                    r, {"expected": 0, "detected": 0, "false_positives": 0}
                )
                bucket["expected"] += 1
                if r in obs_set:
                    bucket["detected"] += 1
        else:
            false_hit = has_review_or_block
            matched = not false_hit
            if false_hit:
                cm["fp"] += 1
                for f in rep.findings:
                    if f.severity.value in {"review", "block"}:
                        bucket = per_rule.setdefault(
                            f.rule_id, {"expected": 0, "detected": 0, "false_positives": 0}
                        )
                        bucket["false_positives"] += 1
            else:
                cm["tn"] += 1
            if size_flagged:
                size_cm["fp"] += 1
            else:
                size_cm["tn"] += 1

        rows.append(
            {
                "case_id": case.case_id,
                "repo": case.repo_name,
                "title": case.title,
                "is_defect": case.is_defect,
                "expected_rules": list(case.expected_rules),
                "observed_rules": observed_rules,
                "quality_status": rep.status.value,
                "composite_score": rep.composite_score,
                "semantic_edits": rep.minimality.production_semantic_edits,
                "ratio": rep.minimality.ratio_to_comparator,
                "matched": matched,
                "rationale": case.rationale,
            }
        )

    def _stats(m: dict[str, int]) -> dict[str, float | int]:
        prec = round(m["tp"] / max(1, m["tp"] + m["fp"]), 4)
        rec = round(m["tp"] / max(1, m["tp"] + m["fn"]), 4)
        f1 = round((2 * prec * rec) / max(1e-9, prec + rec), 4) if (prec + rec) > 0 else 0.0
        fpr = round(m["fp"] / max(1, m["fp"] + m["tn"]), 4)
        return {**m, "precision": prec, "recall": rec, "f1": f1, "false_positive_rate": fpr}

    summary: dict[str, object] = {
        "dataset": "phase9c_blind_unseen_64",
        "unseen_repos": ["ledger_core", "cronparse", "kvcache"],
        "total_patches": len(cases),
        "positive_defects": sum(1 for c in cases if c.is_defect),
        "negative_controls": sum(1 for c in cases if not c.is_defect),
        "policy_id": pol.policy_id,
        "policy_hash": pol.policy_hash(),
        "evidence_rules_metrics": _stats(cm),
        "size_only_baseline_metrics": _stats(size_cm),
        "per_rule": dict(sorted(per_rule.items())),
        "mismatches": [r for r in rows if not r["matched"]],
        "rows": rows,
    }

    if export_dir is not None:
        export_dir.mkdir(parents=True, exist_ok=True)
        (export_dir / "phase9c_blind_holdout.json").write_text(
            json.dumps(summary, indent=2) + "\n", encoding="utf-8"
        )
        with (export_dir / "phase9c_blind_holdout.jsonl").open("w", encoding="utf-8") as jf:
            for row in rows:
                jf.write(json.dumps(row, sort_keys=True) + "\n")
        fieldnames = list(rows[0].keys())
        with (export_dir / "phase9c_blind_holdout.csv").open(
            "w", encoding="utf-8", newline=""
        ) as cf:
            w = csv.DictWriter(cf, fieldnames=fieldnames)
            w.writeheader()
            for row in rows:
                flat = {k: (json.dumps(v) if isinstance(v, list) else v) for k, v in row.items()}
                w.writerow(flat)

    return summary


if __name__ == "__main__":
    res = evaluate_blind_holdout(export_dir=REPO_ROOT / "experiments" / "results")
    print(
        json.dumps(
            {
                "total_patches": res["total_patches"],
                "evidence_rules_metrics": res["evidence_rules_metrics"],
                "size_only_baseline_metrics": res["size_only_baseline_metrics"],
                "mismatches_count": len(res["mismatches"])
                if isinstance(res["mismatches"], list)
                else 0,
                "mismatches": res["mismatches"],
            },
            indent=2,
        )
    )
