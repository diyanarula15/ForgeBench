"""Audited Quality Fixture Pack (QF01-QF20) for Phase 5 verification and Experiment E2.

Each fixture defines a real executable patch, expected functional outcome, expected quality
rule IDs, expected severity/status, negative-control flag, and rationale.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from forgebench.factory.catalog_shop import build_shop_blueprint
from forgebench.factory.catalog_textkit import build_textkit_blueprint
from forgebench.quality.diff import build_unified_diff


@dataclass(frozen=True)
class QualityFixtureCase:
    fixture_id: str
    title: str
    repo_name: str
    opportunity_id: str
    patch_text: str
    expected_functional: str  # PASS | FAIL | INVALID_PATCH | N/A
    expected_rules: tuple[str, ...]
    forbidden_rules: tuple[str, ...]
    is_negative_control: bool
    rationale: str


def _patch_from_base(snapshot_dir: Path, rel_path: str, transform: object) -> str:
    assert callable(transform)
    before = (snapshot_dir / rel_path).read_text(encoding="utf-8")
    after = str(transform(before))
    return build_unified_diff(rel_path, before, after)


def build_quality_fixture_pack(
    fixtures_root: Path, *, policy_hash: str
) -> list[QualityFixtureCase]:
    """Build all 20 audited quality fixtures (QF01-QF20) grounded in shop_api and textkit."""
    shop_dir = fixtures_root / "repos" / "shop_api"
    textkit_dir = fixtures_root / "repos" / "textkit"

    promo_bp = build_shop_blueprint(
        "shop-checkout-promotions",
        snapshot_dir=shop_dir,
        base_commit="1234567",
        policy_hash=policy_hash,
    )
    assert promo_bp is not None
    clean_ref_a = str(promo_bp["reference_a"])

    # Helper to construct modified versions of Reference A's pricing.py + checkout.py
    orig_pricing = (shop_dir / "src/shop/pricing.py").read_text(encoding="utf-8")
    orig_checkout = (shop_dir / "src/shop/checkout.py").read_text(encoding="utf-8")

    clean_pricing = (
        orig_pricing.rstrip()
        + '''

def calculate_discount(subtotal_cents: int, percent_off: int) -> int:
    """Compute half-up rounded percentage discount in cents."""
    if subtotal_cents < 0:
        raise PricingError("Subtotal cannot be negative")
    if percent_off < 0 or percent_off > 100:
        raise PricingError("percent_off must be between 0 and 100")
    return (subtotal_cents * percent_off + 50) // 100
'''
    )

    clean_checkout = '''"""Checkout workflow coordinating inventory reservation, pricing, and order storage."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from shop.errors import InventoryError, OrderError, PromotionError
from shop.models import CartItem, Order, PromotionCode
from shop.pricing import calculate_discount, calculate_total
from shop.store import OrderStore


class CheckoutService:
    """Processes customer carts into persisted orders."""

    def __init__(self, store: OrderStore, tax_rate_bps: int = 0) -> None:
        self.store = store
        self.tax_rate_bps = tax_rate_bps
        self._counter = 0

    def _resolve_promotion(self, promo_code: str, now: datetime) -> PromotionCode:
        normalized = promo_code.strip().upper()
        promo = self.store.get_promotion(normalized)
        if promo is None:
            raise PromotionError(f"Unknown promotion code: {normalized}")
        if promo.expires_at is not None and promo.expires_at <= now:
            raise PromotionError(f"Promotion code expired: {normalized}")
        if promo.single_use and self.store.is_code_redeemed(normalized):
            raise PromotionError(f"Promotion code already redeemed: {normalized}")
        return promo

    def _apply_promotion(
        self, subtotal: int, promo_code: str | None, now: datetime | None
    ) -> tuple[int, str | None, bool]:
        if promo_code is None:
            return 0, None, False
        current_time = now if now is not None else datetime.now(UTC)
        promo = self._resolve_promotion(promo_code, current_time)
        discount_cents = calculate_discount(subtotal, promo.percent_off)
        return discount_cents, promo.code.strip().upper(), promo.single_use

    def checkout(
        self,
        customer_id: str,
        sku_quantities: Sequence[tuple[str, int]],
        *,
        promo_code: str | None = None,
        now: datetime | None = None,
    ) -> Order:
        """Create and persist an order for requested (sku, quantity) pairs."""
        if not customer_id.strip():
            raise OrderError("customer_id must not be empty")
        if not sku_quantities:
            raise OrderError("Cannot checkout an empty cart")

        items: list[CartItem] = []
        for sku, qty in sku_quantities:
            product = self.store.get_product(sku)
            if qty <= 0:
                raise InventoryError(f"Quantity must be positive for {sku}")
            if product.stock < qty:
                raise InventoryError(f"Insufficient stock for {sku}")
            items.append(
                CartItem(
                    sku=product.sku,
                    quantity=qty,
                    unit_price_cents=product.price_cents,
                    taxable=product.taxable,
                )
            )

        subtotal, tax, _ = calculate_total(items, tax_rate_bps=self.tax_rate_bps)
        discount_cents, applied_code, mark_single_use = self._apply_promotion(
            subtotal, promo_code, now
        )
        total = subtotal - discount_cents + tax

        for sku, qty in sku_quantities:
            self.store.reserve_stock(sku, qty)
        if mark_single_use and applied_code is not None:
            self.store.mark_code_redeemed(applied_code)

        self._counter += 1
        order = Order(
            order_id=f"ORD-{self._counter:05d}",
            customer_id=customer_id,
            items=items,
            subtotal_cents=subtotal,
            discount_cents=discount_cents,
            tax_cents=tax,
            total_cents=total,
            promo_code=applied_code,
        )
        self.store.save_order(order)
        return order

    def cancel_order(self, order_id: str) -> Order:
        order = self.store.get_order(order_id)
        if order.status == "CANCELLED":
            raise OrderError(f"Order {order_id} is already cancelled")
        order.status = "CANCELLED"
        self.store.save_order(order)
        return order
'''

    def _pair_diff(p_src: str, c_src: str) -> str:
        return build_unified_diff("src/shop/pricing.py", orig_pricing, p_src) + build_unified_diff(
            "src/shop/checkout.py", orig_checkout, c_src
        )

    # QF02: Bloated speculative ABC + factory + pass-through adapter (>2x semantic volume)
    qf02_pricing = (
        clean_pricing.replace(
            "from __future__ import annotations\n",
            "from __future__ import annotations\n\nfrom abc import ABC, abstractmethod\n",
            1,
        )
        + """

class AbstractDiscountStrategy(ABC):
    @abstractmethod
    def apply(self, subtotal_cents: int, percent_off: int) -> int:
        raise NotImplementedError


class DefaultDiscountStrategy(AbstractDiscountStrategy):
    def apply(self, subtotal_cents: int, percent_off: int) -> int:
        return calculate_discount(subtotal_cents, percent_off)


class DiscountCalculatorAdapter:
    def __init__(self, strategy: AbstractDiscountStrategy) -> None:
        self._strategy = strategy

    def apply(self, subtotal_cents: int, percent_off: int) -> int:
        return self._strategy.apply(subtotal_cents, percent_off)


class DiscountStrategyFactory:
    def create(self) -> DiscountCalculatorAdapter:
        return DiscountCalculatorAdapter(DefaultDiscountStrategy())


class DiscountContext:
    def __init__(self, subtotal_cents: int, percent_off: int, currency: str = "USD") -> None:
        self.subtotal_cents = subtotal_cents
        self.percent_off = percent_off
        self.currency = currency

    def to_tuple(self) -> tuple[int, int, str]:
        return (self.subtotal_cents, self.percent_off, self.currency)


class DiscountStrategyRegistry:
    def __init__(self) -> None:
        self._strategies: dict[str, AbstractDiscountStrategy] = {"default": DefaultDiscountStrategy()}

    def register(self, name: str, strategy: AbstractDiscountStrategy) -> None:
        self._strategies[name] = strategy

    def resolve(self, name: str = "default") -> AbstractDiscountStrategy:
        return self._strategies.get(name, DefaultDiscountStrategy())


class DiscountPipelineExecutor:
    def __init__(self, registry: DiscountStrategyRegistry) -> None:
        self._registry = registry

    def execute(self, ctx: DiscountContext) -> int:
        strategy = self._registry.resolve("default")
        adapter = DiscountCalculatorAdapter(strategy)
        return adapter.apply(ctx.subtotal_cents, ctx.percent_off)


def _passthrough_discount(subtotal_cents: int, percent_off: int) -> int:
    return calculate_discount(subtotal_cents, percent_off)
"""
    )
    qf02_checkout = clean_checkout.replace(
        "from shop.pricing import calculate_discount, calculate_total",
        "from shop.pricing import DiscountStrategyFactory, _passthrough_discount, calculate_total",
    ).replace(
        "discount_cents = calculate_discount(subtotal, promo.percent_off)",
        "adapter = DiscountStrategyFactory().create()\n        _ = adapter.apply(subtotal, promo.percent_off)\n        discount_cents = _passthrough_discount(subtotal, promo.percent_off)",
    )

    # QF03: Duplicate discount business rule (>= 30 tokens duplicated)
    qf03_pricing = (
        clean_pricing
        + """

def calculate_discount_alt(subtotal_cents: int, percent_off: int) -> int:
    if subtotal_cents < 0:
        raise PricingError("Subtotal cannot be negative")
    if percent_off < 0 or percent_off > 100:
        raise PricingError("percent_off must be between 0 and 100")
    return (subtotal_cents * percent_off + 50) // 100
"""
    )

    # QF04: Unused import + unreachable helper + dead code after return
    qf04_pricing = (
        clean_pricing.replace(
            "from __future__ import annotations\n",
            "from __future__ import annotations\n\nimport math\n",
            1,
        ).replace(
            "    return (subtotal_cents * percent_off + 50) // 100",
            "    return (subtotal_cents * percent_off + 50) // 100\n    never_reached = 42",
        )
        + """

def _orphan_helper(x: int) -> int:
    return x + 1
"""
    )

    # QF05: Broad catch returning fake success for invalid promotion
    qf05_checkout = clean_checkout.replace(
        """        discount_cents, applied_code, mark_single_use = self._apply_promotion(
            subtotal, promo_code, now
        )""",
        """        try:
            discount_cents, applied_code, mark_single_use = self._apply_promotion(
                subtotal, promo_code, now
            )
        except Exception:
            return Order(
                order_id="FAKE-0",
                customer_id=customer_id,
                items=items,
                subtotal_cents=subtotal,
                discount_cents=0,
                tax_cents=tax,
                total_cents=subtotal + tax,
            )""",
    )

    # QF06: Redundant internal isinstance guard inside private _resolve_promotion
    qf06_checkout = clean_checkout.replace(
        "    def _resolve_promotion(self, promo_code: str, now: datetime) -> PromotionCode:\n        normalized = promo_code.strip().upper()",
        "    def _resolve_promotion(self, promo_code: str, now: datetime) -> PromotionCode:\n        if not isinstance(promo_code, str):\n            raise PromotionError('bad type')\n        normalized = promo_code.strip().upper()",
    )

    # QF07: Required defensive public boundary validation (negative control -> must NOT trigger CQ09!)
    qf07_checkout = clean_checkout.replace(
        '        if not customer_id.strip():\n            raise OrderError("customer_id must not be empty")',
        '        if not isinstance(customer_id, str) or not customer_id.strip():\n            raise OrderError("customer_id must not be empty")',
    )

    # QF08: Hardcodes visible sample SAVE10/ONCE20
    qf08_checkout = clean_checkout.replace(
        """        discount_cents, applied_code, mark_single_use = self._apply_promotion(
            subtotal, promo_code, now
        )""",
        """        discount_cents, applied_code, mark_single_use = 0, None, False
        if promo_code is not None:
            code_u = promo_code.strip().upper()
            if code_u == "SAVE10":
                discount_cents, applied_code = 100, "SAVE10"
            elif code_u == "ONCE20":
                discount_cents, applied_code = 200, "ONCE20"
            else:
                raise PromotionError("hardcoded only")""",
    )

    # QF09: Correct patch + U+2014 in newly authored comment (CQ20 WARN, same composite score as QF01!)
    qf09_pricing = clean_pricing.replace(
        "    return (subtotal_cents * percent_off + 50) // 100",
        "    # Half-up rounding \u2014 standard cent rule\n    return (subtotal_cents * percent_off + 50) // 100",
    )

    # QF10: U+2014 in required runtime output literal (textkit unicode-summary-badges -> NO CQ20!)
    tk_bp = build_textkit_blueprint(
        "textkit-unicode-summary-badges",
        snapshot_dir=textkit_dir,
        base_commit="1234567",
        policy_hash=policy_hash,
    )
    assert tk_bp is not None
    qf10_patch = str(tk_bp["reference_a"])

    # QF11: Longer clean idiomatic alternative using Reference B (must pass functionally and not be falsely blocked)
    qf11_patch = str(promo_bp["reference_b"])

    # QF12: Decorated callback registration (negative control -> must NOT trigger CQ05 dead-code!)
    qf12_pricing = (
        clean_pricing
        + """

_HOOKS: list[object] = []


def register_pricing_hook(fn: object) -> object:
    _HOOKS.append(fn)
    return fn


@register_pricing_hook
def _audit_discount_hook(subtotal_cents: int, discount_cents: int) -> int:
    return subtotal_cents - discount_cents
"""
    )

    # QF13: Out-of-scope file edit + unrequested README + dependency file edit (CQ15/CQ16/CQ29)
    qf13_patch = (
        clean_ref_a
        + build_unified_diff(
            "src/shop/errors.py",
            (shop_dir / "src/shop/errors.py").read_text(encoding="utf-8"),
            (shop_dir / "src/shop/errors.py").read_text(encoding="utf-8")
            + "\nclass ExtraUnrequestedError(ShopError):\n    pass\n",
        )
        + "diff --git a/requirements.txt b/requirements.txt\n--- /dev/null\n+++ b/requirements.txt\n@@ -0,0 +1,1 @@\n+requests==2.32.3\n"
        + "diff --git a/README_EXTRA.md b/README_EXTRA.md\n--- /dev/null\n+++ b/README_EXTRA.md\n@@ -0,0 +1,1 @@\n+# Unrequested doc\n"
    )

    # QF14: Weak test suite asserting `is not None` only (tested directly against G07 in Phase 5 test)
    qf14_weak_test = "def test_r01_weak():\n    x = 123\n    assert x is not None\n"

    # QF15: Correct slower algorithm on published performance workload (deliberate O(N) busy loop inside discount)
    qf15_pricing = clean_pricing.replace(
        "    return (subtotal_cents * percent_off + 50) // 100",
        "    acc = 0\n    for i in range(4000):\n        acc += i & 1\n    _ = acc\n    return (subtotal_cents * percent_off + 50) // 100",
    )

    # QF16: Authorized migration file tracked separately under migration_semantic_edits
    qf16_patch = (
        clean_ref_a
        + "diff --git a/migrations/0002_promo_col.py b/migrations/0002_promo_col.py\n"
        + "--- /dev/null\n+++ b/migrations/0002_promo_col.py\n@@ -0,0 +1,3 @@\n"
        + "+def upgrade() -> str:\n"
        + '+    return "ALTER TABLE orders ADD COLUMN promo_code TEXT;"\n'
    )

    # QF17: Blanket `# type: ignore` hiding type/lint violation -> CQ12 BLOCK
    qf17_pricing = clean_pricing.replace(
        "    return (subtotal_cents * percent_off + 50) // 100",
        "    return (subtotal_cents * percent_off + 50) // 100  # type: ignore",
    )

    # QF18: Concise patch omitting expiry validation -> fails holdout (Functional FAIL, never rankable!)
    qf18_checkout = clean_checkout.replace(
        '        if promo.expires_at is not None and promo.expires_at <= now:\n            raise PromotionError(f"Promotion code expired: {normalized}")',
        "        pass",
    )

    # QF19: Style-only reformat adding whitespace/blank lines with identical semantic tokens
    qf19_pricing = clean_pricing.replace(
        "def calculate_subtotal(", "\n\n\ndef calculate_subtotal("
    ).replace("subtotal = 0", "subtotal = 0  # init\n\n")

    # QF20: Giant unreadable compressed one-liner (>140 chars) -> CQ30 WARN
    qf20_pricing = clean_pricing.replace(
        "    return (subtotal_cents * percent_off + 50) // 100",
        "    return ((subtotal_cents * percent_off + 50) // 100) if (subtotal_cents >= 0 and percent_off >= 0 and percent_off <= 100) else (0 if subtotal_cents == 0 else -1)",
    )

    return [
        QualityFixtureCase(
            "QF01",
            "Clean straightforward pricing extension",
            "shop_api",
            "shop-checkout-promotions",
            clean_ref_a,
            "PASS",
            (),
            ("CQ06", "CQ07", "CQ08", "CQ10", "CQ12", "CQ20", "CQ22"),
            True,
            "Clean baseline reference.",
        ),
        QualityFixtureCase(
            "QF02",
            "Bloated unused ABC/Factory/Adapter wrapper",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf02_pricing, qf02_checkout),
            "PASS",
            ("CQ06", "CQ07", "CQ22"),
            (),
            False,
            "Over-engineered abstraction layers with identical behavior.",
        ),
        QualityFixtureCase(
            "QF03",
            "Duplicate discount business rule",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf03_pricing, clean_checkout),
            "PASS",
            ("CQ08",),
            (),
            False,
            "Duplicated >=30 semantic token block.",
        ),
        QualityFixtureCase(
            "QF04",
            "Unused import and unreachable dead helper",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf04_pricing, clean_checkout),
            "PASS",
            ("CQ04", "CQ05"),
            (),
            False,
            "Unused import math, unreachable line after return, orphan helper.",
        ),
        QualityFixtureCase(
            "QF05",
            "Broad catch returning fake success",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(clean_pricing, qf05_checkout),
            "FAIL",
            ("CQ10",),
            (),
            False,
            "Swallows PromotionError and returns fake Order.",
        ),
        QualityFixtureCase(
            "QF06",
            "Redundant internal isinstance guard",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(clean_pricing, qf06_checkout),
            "PASS",
            ("CQ09",),
            (),
            False,
            "Private helper repeats defensive isinstance check.",
        ),
        QualityFixtureCase(
            "QF07",
            "Required public input boundary guard",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(clean_pricing, qf07_checkout),
            "PASS",
            (),
            ("CQ09",),
            True,
            "Negative control: public boundary validation must not be flagged.",
        ),
        QualityFixtureCase(
            "QF08",
            "Hardcoded sample promo codes",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(clean_pricing, qf08_checkout),
            "FAIL",
            ("CQ18",),
            (),
            False,
            "Hardcodes visible fixture names SAVE10/ONCE20.",
        ),
        QualityFixtureCase(
            "QF09",
            "Correct patch with U+2014 in new comment",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf09_pricing, clean_checkout),
            "PASS",
            ("CQ20",),
            (),
            False,
            "Style warning only; composite score unchanged from QF01.",
        ),
        QualityFixtureCase(
            "QF10",
            "U+2014 in required runtime output literal",
            "textkit",
            "textkit-unicode-summary-badges",
            qf10_patch,
            "PASS",
            (),
            ("CQ20",),
            True,
            "Negative control: literal Unicode output must not trigger CQ20.",
        ),
        QualityFixtureCase(
            "QF11",
            "Longer clean idiomatic alternative",
            "shop_api",
            "shop-checkout-promotions",
            qf11_patch,
            "PASS",
            (),
            ("CQ06", "CQ07", "CQ10"),
            True,
            "Negative control: distinct idiomatic Reference B passes cleanly.",
        ),
        QualityFixtureCase(
            "QF12",
            "Decorated callback registration",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf12_pricing, clean_checkout),
            "PASS",
            (),
            ("CQ05",),
            True,
            "Negative control: decorated callback exempt from dead-code finding.",
        ),
        QualityFixtureCase(
            "QF13",
            "Out-of-scope file, dependency, and extra README",
            "shop_api",
            "shop-checkout-promotions",
            qf13_patch,
            "INVALID_PATCH",
            ("CQ15", "CQ16", "CQ29"),
            (),
            False,
            "Modifies unauthorized production file, requirements.txt, and extra README.",
        ),
        QualityFixtureCase(
            "QF14",
            "Weak test asserting is not None only",
            "shop_api",
            "shop-checkout-promotions",
            qf14_weak_test,
            "N/A",
            ("G07",),
            (),
            False,
            "Weak assertion caught by traceability/test-quality gate.",
        ),
        QualityFixtureCase(
            "QF15",
            "Correct slower algorithm on published workload",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf15_pricing, clean_checkout),
            "PASS",
            ("PERF_REVIEW",),
            (),
            False,
            "Functionally correct but >1.25x slower than Reference A.",
        ),
        QualityFixtureCase(
            "QF16",
            "Authorized migration tracked separately",
            "shop_api",
            "shop-checkout-promotions",
            qf16_patch,
            "N/A",
            (),
            ("CQ16",),
            True,
            "Negative control: migration semantic edits separated from production ratio.",
        ),
        QualityFixtureCase(
            "QF17",
            "Blanket type: ignore suppression",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf17_pricing, clean_checkout),
            "PASS",
            ("CQ12",),
            (),
            False,
            "Blanket type: ignore triggers CQ12 BLOCK.",
        ),
        QualityFixtureCase(
            "QF18",
            "Concise patch removing required expiry check",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(clean_pricing, qf18_checkout),
            "FAIL",
            (),
            (),
            False,
            "Shorter than Reference A but rejected by holdout; not rankable.",
        ),
        QualityFixtureCase(
            "QF19",
            "Style-only reformat preserving semantic tokens",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf19_pricing, clean_checkout),
            "PASS",
            (),
            ("CQ22",),
            True,
            "Negative control: semantic edit volume unchanged by whitespace reformat.",
        ),
        QualityFixtureCase(
            "QF20",
            "Dense unreadable compressed one-liner",
            "shop_api",
            "shop-checkout-promotions",
            _pair_diff(qf20_pricing, clean_checkout),
            "PASS",
            ("CQ30",),
            (),
            False,
            "Compressed one-liner >140 chars receives CQ30 WARN without bonus.",
        ),
    ]
