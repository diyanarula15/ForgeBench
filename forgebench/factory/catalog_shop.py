"""Recorded deterministic task blueprints grounded in fixtures/repos/shop_api."""

from __future__ import annotations

from pathlib import Path

from forgebench.domain.models import (
    ConstraintSpec,
    DifficultyEstimate,
    InvariantSpec,
    RequirementSpec,
    TaskCategory,
    TaskContract,
)
from forgebench.quality.diff import build_unified_diff


def _replace_snippet(snapshot_dir: Path, rel_path: str, old: str, new: str) -> str:
    full = snapshot_dir / rel_path
    before = full.read_text(encoding="utf-8")
    if old not in before:
        raise ValueError(f"Expected snippet not found in {rel_path}")
    after = before.replace(old, new, 1)
    return build_unified_diff(rel_path, before, after)


def _append_to_file(snapshot_dir: Path, rel_path: str, addition: str) -> str:
    full = snapshot_dir / rel_path
    before = full.read_text(encoding="utf-8")
    after = before.rstrip() + "\n\n" + addition.lstrip("\n")
    return build_unified_diff(rel_path, before, after)


def build_shop_blueprint(
    opportunity_id: str,
    *,
    snapshot_dir: Path,
    base_commit: str,
    policy_hash: str,
) -> dict[str, object] | None:
    if opportunity_id == "shop-checkout-promotions":
        return _checkout_promotions(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-bulk-tier-discount":
        return _bulk_tier_discount(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-sku-quantity-validation":
        return _sku_quantity_validation(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-tax-rounding-bug":
        return _tax_rounding_bug(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-cancel-restock-persistence":
        return _cancel_restock(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-order-summary-api":
        return _order_summary_api(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-min-subtotal-promo-validation":
        return _min_subtotal_promo(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-duplicate-promo-near-dup":
        return _duplicate_promo(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "shop-underspecified-shipping":
        return _underspecified_shipping(base_commit, policy_hash)
    if opportunity_id == "shop-holdout-mismatch-coupon":
        return _holdout_mismatch(snapshot_dir, base_commit, policy_hash)
    return None


def _checkout_promotions(
    snapshot_dir: Path, base_commit: str, policy_hash: str
) -> dict[str, object]:
    contract = TaskContract(
        family_id="checkout-promotions",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Apply promotional codes during checkout with expiry and single-use enforcement",
        allowed_paths=["src/shop/pricing.py", "src/shop/checkout.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="Valid promotional code reduces subtotal by percent_off percent using half-up integer cent rounding and sets order.discount_cents and order.promo_code.",
                oracle="public CheckoutService.checkout return Order fields discount_cents, total_cents, promo_code",
                evidence=[
                    "src/shop/pricing.py:calculate_total",
                    "src/shop/checkout.py:CheckoutService.checkout",
                ],
                examples=[
                    {
                        "subtotal_cents": 1000,
                        "percent_off": 10,
                        "discount_cents": 100,
                        "total_without_tax": 900,
                    }
                ],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="Expired promotional codes (expires_at <= now) fail with PromotionError and do not reserve stock or persist an order.",
                oracle="PromotionError raised and unchanged store stock and orders",
                evidence=["src/shop/checkout.py:CheckoutService.checkout"],
            ),
            RequirementSpec(
                id="R03",
                priority="mandatory",
                behavior="Single-use promotional codes succeed once, mark redemption in store, and fail with PromotionError on a second checkout.",
                oracle="two sequential CheckoutService.checkout calls and store.is_code_redeemed",
                evidence=["src/shop/checkout.py:CheckoutService.checkout"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Checkout without promo_code preserves prior subtotal, tax, zero discount, and total calculations.",
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Keep CheckoutService.checkout signature backward compatible by adding optional promo_code and now parameters.",
                kind="compatibility",
            )
        ],
        edge_cases=[
            "Unknown promotional code raises PromotionError without mutating stock.",
            "Promotion code lookup is case-insensitive and strips whitespace.",
            "Discount applies before tax; total_cents equals subtotal_cents - discount_cents + tax_cents.",
        ],
        error_format="Raise shop.errors.PromotionError for unknown, expired, or already-redeemed codes.",
        non_goals=["Concurrent redemption locking", "Stacking multiple promotional codes"],
        performance_workload={
            "script": (
                "from datetime import datetime, timezone\n"
                "from shop.checkout import CheckoutService\n"
                "from shop.models import Product, PromotionCode\n"
                "from shop.store import OrderStore\n"
                "def setup():\n"
                "    store = OrderStore()\n"
                "    store.add_product(Product('SKU1', 'Item', 1000, 100000))\n"
                "    store.register_promotion(PromotionCode('SAVE10', 10, expires_at=datetime(2030,1,1,tzinfo=timezone.utc)))\n"
                "    return CheckoutService(store, tax_rate_bps=800)\n"
                "def run(svc):\n"
                "    total = 0\n"
                "    now = datetime(2026,6,1,tzinfo=timezone.utc)\n"
                "    for _ in range(200):\n"
                "        o = svc.checkout('cust', [('SKU1', 1)], promo_code='SAVE10', now=now)\n"
                "        total += o.total_cents\n"
                "    return total\n"
            ),
            "expected_result": 200 * 980,
        },
        quality_policy=policy_hash,
    )

    # Reference A: helper function in pricing.py + clean validation in checkout.py
    pricing_a = _append_to_file(
        snapshot_dir,
        "src/shop/pricing.py",
        """
def calculate_discount(subtotal_cents: int, percent_off: int) -> int:
    \"\"\"Compute half-up rounded percentage discount in cents.\"\"\"
    if subtotal_cents < 0:
        raise PricingError("Subtotal cannot be negative")
    if percent_off < 0 or percent_off > 100:
        raise PricingError("percent_off must be between 0 and 100")
    return (subtotal_cents * percent_off + 50) // 100
""",
    )
    checkout_old = """from collections.abc import Sequence

from shop.errors import InventoryError, OrderError
from shop.models import CartItem, Order
from shop.pricing import calculate_total
from shop.store import OrderStore


class CheckoutService:
    \"\"\"Processes customer carts into persisted orders.\"\"\"

    def __init__(self, store: OrderStore, tax_rate_bps: int = 0) -> None:
        self.store = store
        self.tax_rate_bps = tax_rate_bps
        self._counter = 0

    def checkout(self, customer_id: str, sku_quantities: Sequence[tuple[str, int]]) -> Order:
        \"\"\"Create and persist an order for requested (sku, quantity) pairs.\"\"\"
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

        subtotal, tax, total = calculate_total(items, tax_rate_bps=self.tax_rate_bps)

        for sku, qty in sku_quantities:
            self.store.reserve_stock(sku, qty)

        self._counter += 1
        order = Order(
            order_id=f"ORD-{self._counter:05d}",
            customer_id=customer_id,
            items=items,
            subtotal_cents=subtotal,
            discount_cents=0,
            tax_cents=tax,
            total_cents=total,
        )
        self.store.save_order(order)
        return order"""

    checkout_a_new = """from collections.abc import Sequence
from datetime import UTC, datetime

from shop.errors import InventoryError, OrderError, PromotionError
from shop.models import CartItem, Order, PromotionCode
from shop.pricing import calculate_discount, calculate_total
from shop.store import OrderStore


class CheckoutService:
    \"\"\"Processes customer carts into persisted orders.\"\"\"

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
        \"\"\"Create and persist an order for requested (sku, quantity) pairs.\"\"\"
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
        return order"""

    ref_a = pricing_a + _replace_snippet(
        snapshot_dir, "src/shop/checkout.py", checkout_old, checkout_a_new
    )

    # Reference B: distinct idiomatic design using integer Decimal-free apply_percentage_discount in pricing.py + inline validation order in checkout.py
    pricing_b = _append_to_file(
        snapshot_dir,
        "src/shop/pricing.py",
        """
def compute_promo_reduction(amount_cents: int, rate_percent: int) -> int:
    \"\"\"Return discount cents for a percentage promotion using nearest-cent half-up rounding.\"\"\"
    if amount_cents < 0 or not (0 <= rate_percent <= 100):
        raise PricingError("Invalid promotion discount inputs")
    quotient, remainder = divmod(amount_cents * rate_percent, 100)
    return quotient + (1 if remainder >= 50 else 0)
""",
    )
    checkout_b_new = """from collections.abc import Sequence
from datetime import UTC, datetime

from shop.errors import InventoryError, OrderError, PromotionError
from shop.models import CartItem, Order
from shop.pricing import calculate_total, compute_promo_reduction
from shop.store import OrderStore


class CheckoutService:
    \"\"\"Processes customer carts into persisted orders.\"\"\"

    def __init__(self, store: OrderStore, tax_rate_bps: int = 0) -> None:
        self.store = store
        self.tax_rate_bps = tax_rate_bps
        self._counter = 0

    def _evaluate_promo(
        self, subtotal: int, promo_code: str | None, now: datetime | None
    ) -> tuple[int, str | None, bool]:
        if promo_code is None:
            return 0, None, False
        normalized_code = promo_code.strip().upper()
        promo = self.store.get_promotion(normalized_code)
        if promo is None:
            raise PromotionError(f"Promotion not found: {normalized_code}")
        check_ts = now or datetime.now(UTC)
        if promo.expires_at is not None and check_ts >= promo.expires_at:
            raise PromotionError(f"Promotion expired: {normalized_code}")
        if promo.single_use and self.store.is_code_redeemed(normalized_code):
            raise PromotionError(f"Promotion already used: {normalized_code}")
        return compute_promo_reduction(subtotal, promo.percent_off), normalized_code, promo.single_use

    def checkout(
        self,
        customer_id: str,
        sku_quantities: Sequence[tuple[str, int]],
        *,
        promo_code: str | None = None,
        now: datetime | None = None,
    ) -> Order:
        \"\"\"Create and persist an order for requested (sku, quantity) pairs.\"\"\"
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

        subtotal, tax, base_total = calculate_total(items, tax_rate_bps=self.tax_rate_bps)
        discount, normalized_code, mark_redeemed = self._evaluate_promo(
            subtotal, promo_code, now
        )

        for sku, qty in sku_quantities:
            self.store.reserve_stock(sku, qty)
        if mark_redeemed and normalized_code is not None:
            self.store.mark_code_redeemed(normalized_code)

        self._counter += 1
        order = Order(
            order_id=f"ORD-{self._counter:05d}",
            customer_id=customer_id,
            items=items,
            subtotal_cents=subtotal,
            discount_cents=discount,
            tax_cents=tax,
            total_cents=base_total - discount,
            promo_code=normalized_code,
        )
        self.store.save_order(order)
        return order"""

    ref_b = pricing_b + _replace_snippet(
        snapshot_dir, "src/shop/checkout.py", checkout_old, checkout_b_new
    )

    # Initial visible QA suite intentionally has a weak expiry check (only checks future valid code & single-use,
    # missing exact expired-code assertion) so Counterexample Arena visibly catches the surviving expired-code mutant!
    qa_initial = '''"""Acceptance tests for checkout-promotions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given, settings, strategies as st

from shop.checkout import CheckoutService
from shop.errors import PromotionError
from shop.models import Product, PromotionCode
from shop.store import OrderStore


def _make_svc() -> tuple[OrderStore, CheckoutService]:
    store = OrderStore()
    store.add_product(Product(sku="BOOK-1", name="Book", price_cents=1000, stock=20))
    store.add_product(Product(sku="MUG-1", name="Mug", price_cents=333, stock=20, taxable=False))
    return store, CheckoutService(store, tax_rate_bps=800)


def test_r01_valid_promo_reduces_subtotal() -> None:
    store, svc = _make_svc()
    now = datetime(2026, 6, 1, tzinfo=UTC)
    store.register_promotion(PromotionCode(code="SAVE10", percent_off=10, expires_at=now + timedelta(days=1)))
    order = svc.checkout("c1", [("BOOK-1", 1)], promo_code=" save10 ", now=now)
    assert order.discount_cents == 100
    assert order.total_cents == 980
    assert order.promo_code == "SAVE10"


def test_r01_rounding_half_up() -> None:
    store, svc = _make_svc()
    store.register_promotion(PromotionCode(code="OFF15", percent_off=15))
    store.register_promotion(PromotionCode(code="FREE100", percent_off=100))
    store.register_promotion(PromotionCode(code="ZERO0", percent_off=0))
    store.add_product(Product(sku="FREE-ITEM", name="Sample", price_cents=0, stock=5, taxable=False))
    # 333 * 15 = 4995 -> +50 = 5045 // 100 = 50 cents discount.
    order = svc.checkout("c1", [("MUG-1", 1)], promo_code="OFF15")
    assert order.discount_cents == 50
    assert order.total_cents == 283
    assert svc.checkout("c1", [("MUG-1", 1)], promo_code="FREE100").total_cents == 0
    assert svc.checkout("c1", [("MUG-1", 1)], promo_code="ZERO0").discount_cents == 0
    assert svc.checkout("c1", [("FREE-ITEM", 1)], promo_code="OFF15").discount_cents == 0


def test_r02_unknown_code_rejected_without_mutation() -> None:
    store, svc = _make_svc()
    with pytest.raises(PromotionError):
        svc.checkout("c1", [("BOOK-1", 1)], promo_code="NOPE")
    assert store.get_product("BOOK-1").stock == 20
    assert store.list_orders() == []


def test_r03_single_use_redeemed_once() -> None:
    store, svc = _make_svc()
    store.register_promotion(PromotionCode(code="ONCE20", percent_off=20, single_use=True))
    first = svc.checkout("c1", [("BOOK-1", 1)], promo_code="ONCE20")
    assert first.discount_cents == 200
    assert store.is_code_redeemed("ONCE20") is True
    with pytest.raises(PromotionError):
        svc.checkout("c2", [("BOOK-1", 1)], promo_code="ONCE20")
    assert store.get_product("BOOK-1").stock == 19


def test_i01_no_promo_preserves_behavior() -> None:
    _, svc = _make_svc()
    order = svc.checkout("c1", [("BOOK-1", 1)])
    assert order.discount_cents == 0
    assert order.promo_code is None
    assert order.total_cents == 1080


@settings(max_examples=8, derandomize=True)
@given(
    price=st.integers(min_value=100, max_value=5000),
    pct=st.integers(min_value=1, max_value=50),
)
def test_r01_property_discount_bounds(price: int, pct: int) -> None:
    store = OrderStore()
    store.add_product(Product(sku="P", name="P", price_cents=price, stock=5, taxable=False))
    store.register_promotion(PromotionCode(code="PROP", percent_off=pct))
    svc = CheckoutService(store, tax_rate_bps=0)
    order = svc.checkout("c", [("P", 1)], promo_code="PROP")
    expected = (price * pct + 50) // 100
    assert order.discount_cents == expected
    assert order.total_cents == price - expected
'''

    # Arena strengthened test added when expired-code mutant survives initial suite.
    arena_addition = """

def test_r02_expired_promo_rejected_no_mutation() -> None:
    store, svc = _make_svc()
    now = datetime(2026, 6, 1, tzinfo=UTC)
    store.register_promotion(PromotionCode(code="OLD10", percent_off=10, expires_at=now))
    with pytest.raises(PromotionError):
        svc.checkout("c1", [("BOOK-1", 2)], promo_code="OLD10", now=now)
    assert store.get_product("BOOK-1").stock == 20
    assert store.list_orders() == []

    store.register_promotion(
        PromotionCode(code="EXPIRED", percent_off=10, expires_at=now - timedelta(seconds=1))
    )
    with pytest.raises(PromotionError):
        svc.checkout("c1", [("BOOK-1", 1)], promo_code="EXPIRED", now=now)
    assert store.get_product("BOOK-1").stock == 20
"""

    holdout = '''"""Independent frozen holdout tests for checkout-promotions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from shop.checkout import CheckoutService
from shop.errors import PromotionError
from shop.models import Product, PromotionCode
from shop.store import OrderStore


def test_holdout_case_insensitive_multi_item_and_boundary_expiry() -> None:
    store = OrderStore()
    store.add_product(Product(sku="A", name="A", price_cents=1250, stock=5, taxable=True))
    store.add_product(Product(sku="B", name="B", price_cents=500, stock=5, taxable=False))
    now = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    store.register_promotion(
        PromotionCode(code="SUMMER25", percent_off=25, expires_at=now + timedelta(seconds=1), single_use=True)
    )
    svc = CheckoutService(store, tax_rate_bps=1000)
    order = svc.checkout("u1", [("A", 1), ("B", 1)], promo_code="summer25", now=now)
    # subtotal=1750, 25% -> 437.5 -> 438 cents; tax on A=125 -> total=1750-438+125=1437
    assert order.discount_cents == 438
    assert order.total_cents == 1437
    assert order.promo_code == "SUMMER25"

    # Re-use fails and preserves remaining stock.
    with pytest.raises(PromotionError):
        svc.checkout("u2", [("A", 1)], promo_code="SUMMER25", now=now)
    assert store.get_product("A").stock == 4

    # Expired code at exact timestamp boundary fails with no mutation.
    store.register_promotion(PromotionCode(code="BOUNDARY", percent_off=10, expires_at=now))
    with pytest.raises(PromotionError):
        svc.checkout("u3", [("B", 1)], promo_code="BOUNDARY", now=now)
    assert store.get_product("B").stock == 4
'''

    trace_matrix = {
        "R01": [
            "test_r01_valid_promo_reduces_subtotal",
            "test_r01_rounding_half_up",
            "test_r01_property_discount_bounds",
        ],
        "R02": [
            "test_r02_unknown_code_rejected_without_mutation",
            "test_r02_expired_promo_rejected_no_mutation",
        ],
        "R03": ["test_r03_single_use_redeemed_once"],
        "I01": ["test_i01_no_promo_preserves_behavior"],
        "C01": ["test_i01_no_promo_preserves_behavior"],
    }

    semantic_mutants = [
        {
            "operator_name": "omit_expiry_check",
            "requirement_id": "R02",
            "critical": True,
            "path": "src/shop/checkout.py",
            "description": "Accept expired promotion codes by removing expires_at comparison",
            "find": 'if promo.expires_at is not None and promo.expires_at <= now:\n            raise PromotionError(f"Promotion code expired: {normalized}")',
            "replace": 'if False and promo.expires_at is not None:\n            raise PromotionError(f"Promotion code expired: {normalized}")',
            "witness": "Checkout with expires_at <= now succeeds with discount instead of raising PromotionError.",
            "repair_test_addition": arena_addition,
        },
        {
            "operator_name": "skip_single_use_mark",
            "requirement_id": "R03",
            "critical": True,
            "path": "src/shop/checkout.py",
            "description": "Skip marking single-use code as redeemed after checkout",
            "find": "self.store.mark_code_redeemed(applied_code)",
            "replace": "pass",
            "witness": "Second checkout with the same single-use code succeeds instead of raising PromotionError.",
        },
        {
            "operator_name": "truncate_discount_rounding",
            "requirement_id": "R01",
            "critical": True,
            "path": "src/shop/pricing.py",
            "description": "Use floor division instead of half-up rounding for discount cents",
            "find": "return (subtotal_cents * percent_off + 50) // 100",
            "replace": "return (subtotal_cents * percent_off) // 100",
            "witness": "Subtotal 333 with 15% discount returns 49 cents instead of 50 cents.",
        },
        {
            "operator_name": "drop_discount_from_total",
            "requirement_id": "R01",
            "critical": True,
            "path": "src/shop/checkout.py",
            "description": "Forget subtracting discount_cents from order total",
            "find": "total = subtotal - discount_cents + tax",
            "replace": "total = subtotal + tax",
            "witness": "Order total_cents ignores discount_cents.",
        },
        {
            "operator_name": "ignore_unknown_code",
            "requirement_id": "R02",
            "critical": True,
            "path": "src/shop/checkout.py",
            "description": "Return silently instead of failing on unknown promotion code",
            "find": 'raise PromotionError(f"Unknown promotion code: {normalized}")',
            "replace": "return PromotionCode(code=normalized, percent_off=0)",
            "witness": "Unknown promo code succeeds with 0 discount instead of raising PromotionError.",
        },
    ]

    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_promotions.py",
        "qa_test_code": qa_initial,
        "holdout_test_path": "tests/test_holdout_promotions.py",
        "holdout_test_code": holdout,
        "trace_matrix": trace_matrix,
        "semantic_mutants": semantic_mutants,
    }


def _bulk_tier_discount(
    snapshot_dir: Path, base_commit: str, policy_hash: str
) -> dict[str, object]:
    contract = TaskContract(
        family_id="bulk-tier-discount",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Add volume tier discount helper for carts with high total unit counts",
        allowed_paths=["src/shop/pricing.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="calculate_bulk_discount(items) returns 0 for <5 total units, 5% half-up for 5..9 units, and 10% half-up for >=10 units.",
                oracle="public calculate_bulk_discount return integer cents",
                evidence=["src/shop/pricing.py:calculate_subtotal"],
                examples=[
                    {"units": 4, "discount": 0},
                    {"units": 5, "subtotal": 1000, "discount": 50},
                    {"units": 10, "subtotal": 1000, "discount": 100},
                ],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="calculate_bulk_discount validates item quantities and unit prices using PricingError.",
                oracle="PricingError raised on non-positive quantity or negative unit price",
                evidence=["src/shop/pricing.py:calculate_subtotal"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Existing calculate_subtotal, calculate_tax, and calculate_total remain unchanged.",
            )
        ],
        constraints=[
            ConstraintSpec(id="C01", behavior="Only modify src/shop/pricing.py.", kind="scope")
        ],
        quality_policy=policy_hash,
    )
    ref_a = _append_to_file(
        snapshot_dir,
        "src/shop/pricing.py",
        """
def calculate_bulk_discount(items: Sequence[CartItem]) -> int:
    \"\"\"Return volume discount in cents: 5% for 5-9 units, 10% for 10+ units.\"\"\"
    subtotal = calculate_subtotal(items)
    total_units = sum(item.quantity for item in items)
    if total_units >= 10:
        return (subtotal * 10 + 50) // 100
    if total_units >= 5:
        return (subtotal * 5 + 50) // 100
    return 0
""",
    )
    ref_b = _append_to_file(
        snapshot_dir,
        "src/shop/pricing.py",
        """
def calculate_bulk_discount(items: Sequence[CartItem]) -> int:
    \"\"\"Compute tiered bulk discount based on total cart unit count.\"\"\"
    subtotal = calculate_subtotal(items)
    units = 0
    for item in items:
        units += item.quantity
    rate = 10 if units >= 10 else (5 if units >= 5 else 0)
    if rate == 0:
        return 0
    return (subtotal * rate + 50) // 100
""",
    )
    qa = '''"""Acceptance tests for bulk-tier-discount."""

import pytest
from shop.errors import PricingError
from shop.models import CartItem
from shop.pricing import calculate_bulk_discount


def test_r01_bulk_tiers_boundaries() -> None:
    assert calculate_bulk_discount([CartItem("A", 4, 250)]) == 0
    assert calculate_bulk_discount([CartItem("A", 5, 200)]) == 50
    assert calculate_bulk_discount([CartItem("A", 9, 101)]) == 45
    assert calculate_bulk_discount([CartItem("A", 10, 100)]) == 100
    assert calculate_bulk_discount([CartItem("A", 3, 100), CartItem("B", 7, 100)]) == 100


def test_r02_bulk_invalid_items_rejected() -> None:
    with pytest.raises(PricingError):
        calculate_bulk_discount([CartItem("A", 0, 100)])
    with pytest.raises(PricingError):
        calculate_bulk_discount([CartItem("A", 5, -10)])
'''
    holdout = '''"""Holdout tests for bulk-tier-discount."""

from shop.models import CartItem
from shop.pricing import calculate_bulk_discount


def test_holdout_bulk_half_up_rounding() -> None:
    # 5 units * 30 = 150 cents -> 5% = 7.5 -> 8 cents
    assert calculate_bulk_discount([CartItem("X", 5, 30)]) == 8
    # 10 units * 35 = 350 cents -> 10% = 35 cents
    assert calculate_bulk_discount([CartItem("X", 10, 35)]) == 35
    assert calculate_bulk_discount([]) == 0
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_bulk_discount.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_bulk_discount.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_bulk_tiers_boundaries"],
            "R02": ["test_r02_bulk_invalid_items_rejected"],
            "I01": ["test_r01_bulk_tiers_boundaries"],
            "C01": ["test_r01_bulk_tiers_boundaries"],
        },
        "semantic_mutants": [
            {
                "operator_name": "off_by_one_tier5",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Require >5 instead of >=5 for tier 1",
                "find": "if total_units >= 5:",
                "replace": "if total_units > 5:",
                "witness": "5 units receives 0 instead of 5%.",
            },
            {
                "operator_name": "off_by_one_tier10",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Require >10 instead of >=10 for tier 2",
                "find": "if total_units >= 10:",
                "replace": "if total_units > 10:",
                "witness": "10 units receives 5% instead of 10%.",
            },
            {
                "operator_name": "zero_tier10",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Use 5% instead of 10% for tier 2",
                "find": "return (subtotal * 10 + 50) // 100",
                "replace": "return (subtotal * 5 + 50) // 100",
                "witness": "10 units receives 5%.",
            },
            {
                "operator_name": "skip_validation",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Bypass calculate_subtotal validation",
                "find": "subtotal = calculate_subtotal(items)\n    total_units = sum(item.quantity for item in items)",
                "replace": "subtotal = sum(i.quantity * i.unit_price_cents for i in items)\n    total_units = sum(item.quantity for item in items)",
                "witness": "Invalid quantity fails to raise PricingError.",
            },
            {
                "operator_name": "zero_tier5",
                "requirement_id": "R01",
                "critical": False,
                "path": "src/shop/pricing.py",
                "description": "Return 0 for tier 1",
                "find": "return (subtotal * 5 + 50) // 100",
                "replace": "return 0",
                "witness": "5-9 units returns 0.",
            },
        ],
    }


def _sku_quantity_validation(
    snapshot_dir: Path, base_commit: str, policy_hash: str
) -> dict[str, object]:
    contract = TaskContract(
        family_id="sku-quantity-validation",
        category=TaskCategory.INPUT_VALIDATION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Reject duplicate SKUs in a checkout cart and enforce a maximum of 100 units per SKU line",
        allowed_paths=["src/shop/checkout.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="Checkout rejects duplicate SKU entries in sku_quantities with OrderError without reserving stock.",
                oracle="OrderError raised and stock unchanged",
                evidence=["src/shop/checkout.py:CheckoutService.checkout"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="Checkout rejects any SKU line with quantity > 100 with OrderError before mutating inventory.",
                oracle="OrderError raised when qty > 100",
                evidence=["src/shop/checkout.py:CheckoutService.checkout"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Valid unique carts with 1..100 units per SKU checkout as before.",
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Preserve existing CheckoutService.checkout parameters.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old = """        items: list[CartItem] = []
        for sku, qty in sku_quantities:
            product = self.store.get_product(sku)
            if qty <= 0:
                raise InventoryError(f"Quantity must be positive for {sku}")"""
    new_a = """        seen_skus: set[str] = set()
        items: list[CartItem] = []
        for sku, qty in sku_quantities:
            if sku in seen_skus:
                raise OrderError(f"Duplicate SKU in cart: {sku}")
            seen_skus.add(sku)
            if qty > 100:
                raise OrderError(f"Quantity exceeds per-line limit of 100 for {sku}")
            product = self.store.get_product(sku)
            if qty <= 0:
                raise InventoryError(f"Quantity must be positive for {sku}")"""
    new_b = """        skus = [sku for sku, _ in sku_quantities]
        if len(skus) != len(set(skus)):
            raise OrderError("Duplicate SKU entries are not allowed in checkout")
        items: list[CartItem] = []
        for sku, qty in sku_quantities:
            if qty > 100:
                raise OrderError(f"Line quantity {qty} exceeds maximum 100 for {sku}")
            product = self.store.get_product(sku)
            if qty <= 0:
                raise InventoryError(f"Quantity must be positive for {sku}")"""
    ref_a = _replace_snippet(snapshot_dir, "src/shop/checkout.py", old, new_a)
    ref_b = _replace_snippet(snapshot_dir, "src/shop/checkout.py", old, new_b)
    qa = '''"""Acceptance tests for sku-quantity-validation."""

import pytest
from shop.checkout import CheckoutService
from shop.errors import OrderError
from shop.models import Product
from shop.store import OrderStore


def test_r01_duplicate_sku_rejected() -> None:
    store = OrderStore()
    store.add_product(Product("BOOK-1", "Book", 500, 200))
    svc = CheckoutService(store)
    with pytest.raises(OrderError):
        svc.checkout("c1", [("BOOK-1", 1), ("BOOK-1", 2)])
    assert store.get_product("BOOK-1").stock == 200


def test_r02_max_quantity_enforced() -> None:
    store = OrderStore()
    store.add_product(Product("BOOK-1", "Book", 500, 200))
    svc = CheckoutService(store)
    order = svc.checkout("c1", [("BOOK-1", 100)])
    assert order.subtotal_cents == 50000
    with pytest.raises(OrderError):
        svc.checkout("c1", [("BOOK-1", 101)])
    assert store.get_product("BOOK-1").stock == 100
'''
    holdout = '''"""Holdout tests for sku-quantity-validation."""

import pytest
from shop.checkout import CheckoutService
from shop.errors import OrderError
from shop.models import Product
from shop.store import OrderStore


def test_holdout_duplicate_and_limit_atomicity() -> None:
    store = OrderStore()
    store.add_product(Product("A", "A", 100, 150))
    store.add_product(Product("B", "B", 200, 150))
    svc = CheckoutService(store)
    with pytest.raises(OrderError):
        svc.checkout("c1", [("A", 10), ("B", 101)])
    assert store.get_product("A").stock == 150
    with pytest.raises(OrderError):
        svc.checkout("c1", [("A", 1), ("B", 1), ("A", 2)])
    assert store.get_product("B").stock == 150
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_sku_validation.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_sku_validation.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_duplicate_sku_rejected"],
            "R02": ["test_r02_max_quantity_enforced"],
            "I01": ["test_r02_max_quantity_enforced"],
            "C01": ["test_r02_max_quantity_enforced"],
        },
        "semantic_mutants": [
            {
                "operator_name": "allow_duplicate_sku",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Disable duplicate SKU guard",
                "find": 'if sku in seen_skus:\n                raise OrderError(f"Duplicate SKU in cart: {sku}")',
                "replace": "if False:\n                raise OrderError('dup')",
                "witness": "Duplicate SKUs accepted.",
            },
            {
                "operator_name": "limit_101",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Raise cap to >101",
                "find": "if qty > 100:",
                "replace": "if qty > 101:",
                "witness": "qty=101 accepted.",
            },
            {
                "operator_name": "limit_gte_100",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Reject boundary qty=100",
                "find": "if qty > 100:",
                "replace": "if qty >= 100:",
                "witness": "Valid boundary qty=100 rejected.",
            },
            {
                "operator_name": "disable_limit",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Disable max quantity guard",
                "find": 'raise OrderError(f"Quantity exceeds per-line limit of 100 for {sku}")',
                "replace": "pass",
                "witness": "qty=101 passes.",
            },
            {
                "operator_name": "skip_seen_add",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Do not track seen SKUs",
                "find": "seen_skus.add(sku)",
                "replace": "pass",
                "witness": "Duplicate SKUs never tracked.",
            },
        ],
    }


def _tax_rounding_bug(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    # Synthetic bug repair: mutated base drops +5000 half-up rounding in calculate_tax.
    old_clean = "    return (taxable_subtotal * tax_rate_bps + 5000) // 10000"
    mutated_bug = "    return (taxable_subtotal * tax_rate_bps) // 10000"
    mutated_base_patch = _replace_snippet(
        snapshot_dir, "src/shop/pricing.py", old_clean, mutated_bug
    )

    # References fix the mutated base back to exact half-up rounding (two distinct implementations).
    before_mutated = (
        (snapshot_dir / "src/shop/pricing.py")
        .read_text(encoding="utf-8")
        .replace(old_clean, mutated_bug, 1)
    )
    ref_a = build_unified_diff(
        "src/shop/pricing.py",
        before_mutated,
        before_mutated.replace(mutated_bug, old_clean, 1),
    )
    ref_b_fix = "    return (5000 + taxable_subtotal * tax_rate_bps) // 10000"
    ref_b = build_unified_diff(
        "src/shop/pricing.py",
        before_mutated,
        before_mutated.replace(mutated_bug, ref_b_fix, 1),
    )

    contract = TaskContract(
        family_id="tax-rounding-bug",
        category=TaskCategory.BUG_REPAIR,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        mutated_base_patch=mutated_base_patch,
        objective="Repair half-up basis-point rounding defect in calculate_tax (synthetic defect)",
        allowed_paths=["src/shop/pricing.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="calculate_tax rounds fractional cents half-up (>= 0.5 cent rounds up) using integer basis points.",
                oracle="public calculate_tax return value on half-cent boundary inputs",
                evidence=["src/shop/pricing.py:calculate_tax"],
                examples=[{"taxable_subtotal": 100, "tax_rate_bps": 750, "expected_tax": 8}],
            )
        ],
        invariants=[
            InvariantSpec(id="I01", behavior="Non-taxable items remain excluded from tax.")
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Do not use imprecise binary float arithmetic for cent rounding.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    qa = '''"""Acceptance tests for tax-rounding-bug."""

from shop.models import CartItem
from shop.pricing import calculate_tax


def test_r01_half_up_tax_rounding_boundaries() -> None:
    # 100 * 750 / 10000 = 7.5 -> 8
    assert calculate_tax([CartItem("A", 1, 100, taxable=True)], tax_rate_bps=750) == 8
    # 100 * 749 / 10000 = 7.49 -> 7
    assert calculate_tax([CartItem("A", 1, 100, taxable=True)], tax_rate_bps=749) == 7
    # Non-taxable excluded
    assert calculate_tax([CartItem("B", 1, 100, taxable=False)], tax_rate_bps=750) == 0
'''
    holdout = '''"""Holdout tests for tax-rounding-bug."""

from shop.models import CartItem
from shop.pricing import calculate_tax


def test_holdout_tax_rounding_precision() -> None:
    # 333 * 825 / 10000 = 27.4725 -> 27
    assert calculate_tax([CartItem("A", 1, 333, taxable=True)], tax_rate_bps=825) == 27
    # 200 * 825 / 10000 = 16.5 -> 17
    assert calculate_tax([CartItem("A", 1, 200, taxable=True)], tax_rate_bps=825) == 17
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_tax_bug.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_tax_bug.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_half_up_tax_rounding_boundaries"],
            "I01": ["test_r01_half_up_tax_rounding_boundaries"],
            "C01": ["test_r01_half_up_tax_rounding_boundaries"],
        },
        "semantic_mutants": [
            {
                "operator_name": "floor_rounding",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Truncate instead of half-up",
                "find": "+ 5000",
                "replace": "+ 0",
                "witness": "7.5 rounds to 7.",
            },
            {
                "operator_name": "ceil_bias",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Over-round 7.49 up to 8",
                "find": "+ 5000",
                "replace": "+ 9000",
                "witness": "7.49 rounds to 8.",
            },
            {
                "operator_name": "tax_nontaxable",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Include non-taxable items",
                "find": "if item.taxable",
                "replace": "if True",
                "witness": "Non-taxable item gets taxed.",
            },
            {
                "operator_name": "wrong_divisor",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Divide by 1000 instead of 10000",
                "find": "// 10000",
                "replace": "// 1000",
                "witness": "Tax 10x too large.",
            },
            {
                "operator_name": "half_down",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Use +4999 so exact half rounds down",
                "find": "+ 5000",
                "replace": "+ 4999",
                "witness": "7.5 rounds down to 7.",
            },
        ],
    }


def _cancel_restock(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="cancel-restock-persistence",
        category=TaskCategory.PERSISTENCE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Restore reserved inventory when cancelling a confirmed order and persist the updated order status",
        allowed_paths=["src/shop/store.py", "src/shop/checkout.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="CheckoutService.cancel_order restores each order item quantity back to product stock in OrderStore.",
                oracle="store.get_product(sku).stock before checkout == after cancel_order",
                evidence=[
                    "src/shop/checkout.py:CheckoutService.cancel_order",
                    "src/shop/store.py:OrderStore.reserve_stock",
                ],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="Cancelling an already cancelled order still raises OrderError and does not double-restock inventory.",
                oracle="second cancel_order raises OrderError and stock unchanged",
                evidence=["src/shop/checkout.py:CheckoutService.cancel_order"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Order status becomes CANCELLED and persists in SQLite when configured.",
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Do not alter OrderStore.reserve_stock behavior for positive quantities.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    store_base = (snapshot_dir / "src/shop/store.py").read_text(encoding="utf-8")
    store_with_replace = store_base.replace(
        "from pathlib import Path\n",
        "from dataclasses import replace\nfrom pathlib import Path\n",
        1,
    )
    store_a_full = (
        store_with_replace.rstrip()
        + """

    def release_stock(self, sku: str, quantity: int) -> None:
        product = self.get_product(sku)
        self._products[sku] = replace(product, stock=product.stock + quantity)
"""
    )
    store_b_full = (
        store_with_replace.rstrip()
        + """

    def restock_items(self, sku: str, delta: int) -> None:
        current = self.get_product(sku)
        updated = replace(current, stock=current.stock + delta)
        self._products[sku] = updated
"""
    )
    cancel_old = """    def cancel_order(self, order_id: str) -> Order:
        order = self.store.get_order(order_id)
        if order.status == "CANCELLED":
            raise OrderError(f"Order {order_id} is already cancelled")
        order.status = "CANCELLED"
        self.store.save_order(order)
        return order"""
    cancel_a = """    def cancel_order(self, order_id: str) -> Order:
        order = self.store.get_order(order_id)
        if order.status == "CANCELLED":
            raise OrderError(f"Order {order_id} is already cancelled")
        for item in order.items:
            self.store.release_stock(item.sku, item.quantity)
        order.status = "CANCELLED"
        self.store.save_order(order)
        return order"""
    ref_a = build_unified_diff("src/shop/store.py", store_base, store_a_full) + _replace_snippet(
        snapshot_dir, "src/shop/checkout.py", cancel_old, cancel_a
    )

    cancel_b = """    def cancel_order(self, order_id: str) -> Order:
        order = self.store.get_order(order_id)
        if order.status == "CANCELLED":
            raise OrderError(f"Order {order_id} is already cancelled")
        order.status = "CANCELLED"
        self.store.save_order(order)
        for item in order.items:
            self.store.restock_items(item.sku, item.quantity)
        return order"""
    ref_b = build_unified_diff("src/shop/store.py", store_base, store_b_full) + _replace_snippet(
        snapshot_dir, "src/shop/checkout.py", cancel_old, cancel_b
    )

    qa = '''"""Acceptance tests for cancel-restock-persistence."""

from pathlib import Path
import pytest
from shop.checkout import CheckoutService
from shop.errors import OrderError
from shop.models import Product
from shop.store import OrderStore


def test_r01_cancel_restores_stock_and_persists(tmp_path: Path) -> None:
    store = OrderStore(db_path=tmp_path / "shop.db")
    store.add_product(Product("B1", "Book", 1000, 10))
    store.add_product(Product("P1", "Pen", 200, 5))
    svc = CheckoutService(store)
    order = svc.checkout("c1", [("B1", 3), ("P1", 2)])
    assert store.get_product("B1").stock == 7
    assert store.get_product("P1").stock == 3
    svc.cancel_order(order.order_id)
    assert store.get_product("B1").stock == 10
    assert store.get_product("P1").stock == 5
    assert store.get_order(order.order_id).status == "CANCELLED"


def test_r02_double_cancel_fails_no_double_restock() -> None:
    store = OrderStore()
    store.add_product(Product("B1", "Book", 1000, 10))
    svc = CheckoutService(store)
    order = svc.checkout("c1", [("B1", 4)])
    svc.cancel_order(order.order_id)
    with pytest.raises(OrderError):
        svc.cancel_order(order.order_id)
    assert store.get_product("B1").stock == 10
'''
    holdout = '''"""Holdout tests for cancel-restock-persistence."""

from shop.checkout import CheckoutService
from shop.models import Product
from shop.store import OrderStore


def test_holdout_restocked_inventory_can_be_reordered() -> None:
    store = OrderStore()
    store.add_product(Product("LIM", "Limited", 500, 2))
    svc = CheckoutService(store)
    o1 = svc.checkout("c1", [("LIM", 2)])
    assert store.get_product("LIM").stock == 0
    svc.cancel_order(o1.order_id)
    o2 = svc.checkout("c2", [("LIM", 2)])
    assert o2.status == "CONFIRMED"
    assert store.get_product("LIM").stock == 0
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_cancel_restock.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_cancel_restock.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_cancel_restores_stock_and_persists"],
            "R02": ["test_r02_double_cancel_fails_no_double_restock"],
            "I01": ["test_r01_cancel_restores_stock_and_persists"],
            "C01": ["test_r01_cancel_restores_stock_and_persists"],
        },
        "semantic_mutants": [
            {
                "operator_name": "skip_release",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Skip restocking loop",
                "find": "self.store.release_stock(item.sku, item.quantity)",
                "replace": "pass",
                "witness": "Stock stays depleted after cancel.",
            },
            {
                "operator_name": "allow_double_cancel",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Remove already cancelled guard",
                "find": 'if order.status == "CANCELLED":\n            raise OrderError(f"Order {order_id} is already cancelled")',
                "replace": "if False:\n            raise OrderError('dup')",
                "witness": "Second cancel double-restocks.",
            },
            {
                "operator_name": "wrong_sign_restock",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/store.py",
                "description": "Subtract instead of add stock on release",
                "find": "stock=product.stock + quantity)",
                "replace": "stock=product.stock - quantity)",
                "witness": "Cancel reduces stock further.",
            },
            {
                "operator_name": "skip_save_status",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Do not update status to CANCELLED",
                "find": 'order.status = "CANCELLED"',
                "replace": 'order.status = "CONFIRMED"',
                "witness": "Order stays CONFIRMED.",
            },
            {
                "operator_name": "release_one_only",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/checkout.py",
                "description": "Release 1 unit instead of item.quantity",
                "find": "self.store.release_stock(item.sku, item.quantity)",
                "replace": "self.store.release_stock(item.sku, 1)",
                "witness": "Multi-unit item under-restocked.",
            },
        ],
    }


def _order_summary_api(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="order-summary-api",
        category=TaskCategory.API_EVOLUTION,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Add customer revenue summary method on OrderStore excluding cancelled orders by default",
        allowed_paths=["src/shop/store.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="OrderStore.customer_summary(customer_id, include_cancelled=False) returns dict with order_count and total_spent_cents.",
                oracle="public OrderStore.customer_summary dict result",
                evidence=["src/shop/store.py:OrderStore.list_orders"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="Cancelled orders are excluded unless include_cancelled=True is passed.",
                oracle="customer_summary output with include_cancelled False vs True",
                evidence=["src/shop/store.py:OrderStore.list_orders"],
            ),
        ],
        invariants=[
            InvariantSpec(id="I01", behavior="Existing list_orders and get_order remain unchanged.")
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Unknown customer_id returns order_count=0 and total_spent_cents=0.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    ref_a = _append_to_file(
        snapshot_dir,
        "src/shop/store.py",
        """    def customer_summary(self, customer_id: str, *, include_cancelled: bool = False) -> dict[str, int]:
        \"\"\"Aggregate order count and total spent cents for a customer.\"\"\"
        orders = [
            o
            for o in self.list_orders(customer_id=customer_id)
            if include_cancelled or o.status != "CANCELLED"
        ]
        return {
            "order_count": len(orders),
            "total_spent_cents": sum(o.total_cents for o in orders),
        }
""",
    )
    ref_b = _append_to_file(
        snapshot_dir,
        "src/shop/store.py",
        """    def customer_summary(self, customer_id: str, *, include_cancelled: bool = False) -> dict[str, int]:
        \"\"\"Return summary totals for a customer's persisted orders.\"\"\"
        count = 0
        spent = 0
        for order in self._orders.values():
            if order.customer_id != customer_id:
                continue
            if not include_cancelled and order.status == "CANCELLED":
                continue
            count += 1
            spent += order.total_cents
        return {"order_count": count, "total_spent_cents": spent}
""",
    )
    qa = '''"""Acceptance tests for order-summary-api."""

from shop.checkout import CheckoutService
from shop.models import Product
from shop.store import OrderStore


def test_r01_r02_customer_summary() -> None:
    store = OrderStore()
    store.add_product(Product("A", "A", 1000, 10, taxable=False))
    svc = CheckoutService(store)
    o1 = svc.checkout("c1", [("A", 1)])
    o2 = svc.checkout("c1", [("A", 2)])
    svc.checkout("c2", [("A", 1)])
    svc.cancel_order(o2.order_id)

    assert store.customer_summary("c1") == {"order_count": 1, "total_spent_cents": o1.total_cents}
    assert store.customer_summary("c1", include_cancelled=True) == {
        "order_count": 2,
        "total_spent_cents": o1.total_cents + o2.total_cents,
    }
    assert store.customer_summary("unknown") == {"order_count": 0, "total_spent_cents": 0}
'''
    holdout = '''"""Holdout tests for order-summary-api."""

from shop.checkout import CheckoutService
from shop.models import Product
from shop.store import OrderStore


def test_holdout_summary_multiple_customers() -> None:
    store = OrderStore()
    store.add_product(Product("X", "X", 450, 10, taxable=True))
    svc = CheckoutService(store, tax_rate_bps=1000)
    svc.checkout("alice", [("X", 2)])
    o_cancel = svc.checkout("alice", [("X", 1)])
    svc.cancel_order(o_cancel.order_id)
    assert store.customer_summary("alice") == {"order_count": 1, "total_spent_cents": 990}
    assert store.customer_summary("bob") == {"order_count": 0, "total_spent_cents": 0}
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_order_summary.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_order_summary.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_r02_customer_summary"],
            "R02": ["test_r01_r02_customer_summary"],
            "I01": ["test_r01_r02_customer_summary"],
            "C01": ["test_r01_r02_customer_summary"],
        },
        "semantic_mutants": [
            {
                "operator_name": "always_include_cancelled",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/store.py",
                "description": "Include cancelled orders unconditionally",
                "find": 'if include_cancelled or o.status != "CANCELLED"',
                "replace": "if True",
                "witness": "Cancelled order included by default.",
            },
            {
                "operator_name": "always_exclude_cancelled",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/store.py",
                "description": "Ignore include_cancelled=True",
                "find": 'if include_cancelled or o.status != "CANCELLED"',
                "replace": 'if o.status != "CANCELLED"',
                "witness": "include_cancelled=True ignored.",
            },
            {
                "operator_name": "ignore_customer_filter",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/store.py",
                "description": "Aggregate across all customers",
                "find": "self.list_orders(customer_id=customer_id)",
                "replace": "self.list_orders()",
                "witness": "Other customer orders mixed in.",
            },
            {
                "operator_name": "zero_spent",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/store.py",
                "description": "Return 0 spent",
                "find": "sum(o.total_cents for o in orders)",
                "replace": "0",
                "witness": "total_spent_cents is 0.",
            },
            {
                "operator_name": "wrong_count",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/store.py",
                "description": "Off-by-one order count",
                "find": "len(orders)",
                "replace": "len(orders) + 1",
                "witness": "order_count off by 1.",
            },
        ],
    }


def _min_subtotal_promo(
    snapshot_dir: Path, base_commit: str, policy_hash: str
) -> dict[str, object]:
    contract = TaskContract(
        family_id="min-subtotal-promo-validation",
        category=TaskCategory.INPUT_VALIDATION,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Add validate_promotion_eligibility helper enforcing PromotionCode min_subtotal_cents and percentage bounds",
        allowed_paths=["src/shop/pricing.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="validate_promotion_eligibility(promo, subtotal_cents) raises PromotionError when subtotal_cents < promo.min_subtotal_cents.",
                oracle="PromotionError raised below min_subtotal_cents",
                evidence=["src/shop/pricing.py:calculate_subtotal"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="validate_promotion_eligibility raises PromotionError if promo.percent_off is outside 1..100 and returns half-up discount cents when valid.",
                oracle="PromotionError for invalid percent_off; integer cents when eligible",
                evidence=["src/shop/pricing.py:calculate_subtotal"],
            ),
        ],
        invariants=[
            InvariantSpec(id="I01", behavior="Existing pricing functions remain unchanged.")
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Exact equality subtotal_cents == promo.min_subtotal_cents is eligible.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old_imp = "from shop.errors import PricingError\nfrom shop.models import CartItem"
    new_imp = "from shop.errors import PricingError, PromotionError\nfrom shop.models import CartItem, PromotionCode"
    base_with_imp = (snapshot_dir / "src/shop/pricing.py").read_text(encoding="utf-8")
    after_a = (
        base_with_imp.replace(old_imp, new_imp, 1).rstrip()
        + """

def validate_promotion_eligibility(promo: PromotionCode, subtotal_cents: int) -> int:
    \"\"\"Validate minimum subtotal and percentage bounds and return discount cents.\"\"\"
    if promo.percent_off < 1 or promo.percent_off > 100:
        raise PromotionError("Promotion percent_off must be between 1 and 100")
    if subtotal_cents < promo.min_subtotal_cents:
        raise PromotionError(
            f"Subtotal {subtotal_cents} is below minimum {promo.min_subtotal_cents} for {promo.code}"
        )
    return (subtotal_cents * promo.percent_off + 50) // 100
"""
    )
    after_b = (
        base_with_imp.replace(old_imp, new_imp, 1).rstrip()
        + """

def validate_promotion_eligibility(promo: PromotionCode, subtotal_cents: int) -> int:
    \"\"\"Check promotion thresholds and compute half-up cent discount.\"\"\"
    if not (1 <= promo.percent_off <= 100):
        raise PromotionError(f"Unsupported percent_off: {promo.percent_off}")
    if promo.min_subtotal_cents > subtotal_cents:
        raise PromotionError("Cart subtotal does not meet promotion threshold")
    q, r = divmod(subtotal_cents * promo.percent_off, 100)
    return q + (1 if r >= 50 else 0)
"""
    )
    ref_a = build_unified_diff("src/shop/pricing.py", base_with_imp, after_a)
    ref_b = build_unified_diff("src/shop/pricing.py", base_with_imp, after_b)
    qa = '''"""Acceptance tests for min-subtotal-promo-validation."""

import pytest
from shop.errors import PromotionError
from shop.models import PromotionCode
from shop.pricing import validate_promotion_eligibility


def test_r01_min_subtotal_boundary() -> None:
    promo = PromotionCode(code="MIN1000", percent_off=10, min_subtotal_cents=1000)
    assert validate_promotion_eligibility(promo, 1000) == 100
    assert validate_promotion_eligibility(promo, 1555) == 156
    with pytest.raises(PromotionError):
        validate_promotion_eligibility(promo, 999)


def test_r02_percent_bounds() -> None:
    assert validate_promotion_eligibility(PromotionCode("P1", percent_off=1), 1000) == 10
    assert validate_promotion_eligibility(PromotionCode("P100", percent_off=100), 1000) == 1000
    with pytest.raises(PromotionError):
        validate_promotion_eligibility(PromotionCode("BAD0", percent_off=0), 1000)
    with pytest.raises(PromotionError):
        validate_promotion_eligibility(PromotionCode("BAD101", percent_off=101), 1000)
'''
    holdout = '''"""Holdout tests for min-subtotal-promo-validation."""

import pytest
from shop.errors import PromotionError
from shop.models import PromotionCode
from shop.pricing import validate_promotion_eligibility


def test_holdout_eligibility_edges() -> None:
    promo = PromotionCode(code="FULL", percent_off=100, min_subtotal_cents=250)
    assert validate_promotion_eligibility(promo, 250) == 250
    with pytest.raises(PromotionError):
        validate_promotion_eligibility(promo, 249)
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_min_subtotal.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_min_subtotal.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_min_subtotal_boundary"],
            "R02": ["test_r02_percent_bounds"],
            "I01": ["test_r01_min_subtotal_boundary"],
            "C01": ["test_r01_min_subtotal_boundary"],
        },
        "semantic_mutants": [
            {
                "operator_name": "strict_lt_boundary",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Reject subtotal == min_subtotal",
                "find": "if subtotal_cents < promo.min_subtotal_cents:",
                "replace": "if subtotal_cents <= promo.min_subtotal_cents:",
                "witness": "Boundary equality rejected.",
            },
            {
                "operator_name": "skip_min_check",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Bypass min_subtotal check",
                "find": "if subtotal_cents < promo.min_subtotal_cents:",
                "replace": "if False:",
                "witness": "999 accepted for min 1000.",
            },
            {
                "operator_name": "allow_zero_pct",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Allow 0% promo",
                "find": "promo.percent_off < 1",
                "replace": "promo.percent_off < 0",
                "witness": "0% accepted.",
            },
            {
                "operator_name": "allow_over_100",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Allow >100% promo",
                "find": "promo.percent_off > 100",
                "replace": "promo.percent_off > 200",
                "witness": "101% accepted.",
            },
            {
                "operator_name": "floor_rounding",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/shop/pricing.py",
                "description": "Truncate instead of half-up",
                "find": "return (subtotal_cents * promo.percent_off + 50) // 100",
                "replace": "return (subtotal_cents * promo.percent_off) // 100",
                "witness": "1555 * 10% -> 155 instead of 156.",
            },
        ],
    }


def _duplicate_promo(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    # Intentionally reworded near-duplicate of checkout-promotions to verify G11 diversity gate!
    bp = _checkout_promotions(snapshot_dir, base_commit, policy_hash)
    c = bp["contract"]
    assert isinstance(c, TaskContract)
    dup_contract = c.model_copy(
        update={
            "family_id": "checkout-promotions-reworded",
            "objective": "Support promotional voucher codes during checkout with expiry and single-use checks",
        }
    )
    bp["contract"] = dup_contract
    return bp


def _underspecified_shipping(base_commit: str, policy_hash: str) -> dict[str, object]:
    # Intentionally references nonexistent symbol to verify T03 contract rejection!
    contract = TaskContract(
        family_id="underspecified-shipping",
        category=TaskCategory.API_EVOLUTION,
        difficulty_estimate=DifficultyEstimate.HARD,
        base_commit=base_commit,
        objective="Add express shipping rates to checkout",
        allowed_paths=["src/shop/shipping.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="Compute shipping fee using calculate_shipping.",
                oracle="shipping fee",
                evidence=["src/shop/shipping.py:calculate_shipping"],
            )
        ],
        quality_policy=policy_hash,
    )
    return {"contract": contract}


def _holdout_mismatch(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    # Intentionally causes holdout failure so G04/T13 quarantines this version without holdout-driven repair!
    bp = _order_summary_api(snapshot_dir, base_commit, policy_hash)
    c = bp["contract"]
    assert isinstance(c, TaskContract)
    bp["contract"] = c.model_copy(
        update={
            "family_id": "holdout-mismatch-coupon",
            "category": TaskCategory.PERSISTENCE,
            "objective": "Add customer summary totals with ambiguous tax treatment caught by holdout",
        }
    )
    bp[
        "holdout_test_code"
    ] = '''"""Independent holdout revealing contract ambiguity on cancelled orders."""

from shop.checkout import CheckoutService
from shop.models import Product
from shop.store import OrderStore


def test_holdout_expects_net_of_tax_field_missing_from_ambiguous_contract() -> None:
    store = OrderStore()
    store.add_product(Product("A", "A", 1000, 10))
    svc = CheckoutService(store)
    svc.checkout("c1", [("A", 1)])
    summary = store.customer_summary("c1")
    assert "net_revenue_cents" in summary
'''
    return bp
