"""Baseline test suite for shop_api."""

from __future__ import annotations

from pathlib import Path

import pytest

from shop.checkout import CheckoutService
from shop.errors import InventoryError, OrderError, PricingError
from shop.models import CartItem, Product
from shop.pricing import calculate_subtotal, calculate_tax, calculate_total
from shop.store import OrderStore


def _build_service(tmp_path: Path | None = None) -> tuple[OrderStore, CheckoutService]:
    store = OrderStore(db_path=(tmp_path / "shop.db") if tmp_path else None)
    store.add_product(Product(sku="BOOK-1", name="Handbook", price_cents=1000, stock=10))
    store.add_product(Product(sku="PEN-1", name="Pen", price_cents=250, stock=5, taxable=False))
    return store, CheckoutService(store, tax_rate_bps=800)


def test_calculate_subtotal_and_tax() -> None:
    items = [
        CartItem(sku="BOOK-1", quantity=2, unit_price_cents=1000, taxable=True),
        CartItem(sku="PEN-1", quantity=2, unit_price_cents=250, taxable=False),
    ]
    assert calculate_subtotal(items) == 2500
    assert calculate_tax(items, tax_rate_bps=800) == 160
    assert calculate_total(items, tax_rate_bps=800) == (2500, 160, 2660)


def test_pricing_rejects_invalid_inputs() -> None:
    with pytest.raises(PricingError):
        calculate_subtotal([CartItem(sku="A", quantity=0, unit_price_cents=100)])
    with pytest.raises(PricingError):
        calculate_tax([], tax_rate_bps=-5)


def test_checkout_reserves_stock_and_persists(tmp_path: Path) -> None:
    store, svc = _build_service(tmp_path)
    order = svc.checkout("cust-1", [("BOOK-1", 2), ("PEN-1", 1)])
    assert order.order_id == "ORD-00001"
    assert order.subtotal_cents == 2250
    assert order.tax_cents == 160
    assert order.total_cents == 2410
    assert store.get_product("BOOK-1").stock == 8
    assert store.get_order("ORD-00001").total_cents == 2410


def test_checkout_insufficient_stock_does_not_mutate_store() -> None:
    store, svc = _build_service()
    with pytest.raises(InventoryError):
        svc.checkout("cust-1", [("BOOK-1", 1), ("PEN-1", 99)])
    assert store.get_product("BOOK-1").stock == 10
    assert store.list_orders() == []


def test_checkout_empty_cart_and_cancel() -> None:
    _, svc = _build_service()
    with pytest.raises(OrderError):
        svc.checkout("cust-1", [])
    order = svc.checkout("cust-2", [("BOOK-1", 1)])
    cancelled = svc.cancel_order(order.order_id)
    assert cancelled.status == "CANCELLED"
    with pytest.raises(OrderError):
        svc.cancel_order(order.order_id)
