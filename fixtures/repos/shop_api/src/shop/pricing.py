"""Cart subtotal, tax, and order total calculations in integer cents."""

from __future__ import annotations

from collections.abc import Sequence

from shop.errors import PricingError
from shop.models import CartItem


def calculate_subtotal(items: Sequence[CartItem]) -> int:
    """Compute sum of quantity * unit_price_cents across cart items."""
    subtotal = 0
    for item in items:
        if item.quantity <= 0:
            raise PricingError(f"Quantity must be positive for SKU {item.sku}")
        if item.unit_price_cents < 0:
            raise PricingError(f"Unit price cannot be negative for SKU {item.sku}")
        subtotal += item.quantity * item.unit_price_cents
    return subtotal


def calculate_tax(items: Sequence[CartItem], tax_rate_bps: int = 0) -> int:
    """Compute tax in cents using basis points (100 bps = 1%) with half-up rounding."""
    if tax_rate_bps < 0 or tax_rate_bps > 5000:
        raise PricingError("Tax rate basis points must be between 0 and 5000")
    taxable_subtotal = sum(item.quantity * item.unit_price_cents for item in items if item.taxable)
    return (taxable_subtotal * tax_rate_bps + 5000) // 10000


def calculate_total(items: Sequence[CartItem], tax_rate_bps: int = 0) -> tuple[int, int, int]:
    """Return (subtotal_cents, tax_cents, total_cents)."""
    subtotal = calculate_subtotal(items)
    tax = calculate_tax(items, tax_rate_bps=tax_rate_bps)
    return subtotal, tax, subtotal + tax
