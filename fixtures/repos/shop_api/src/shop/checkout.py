"""Checkout workflow coordinating inventory reservation, pricing, and order storage."""

from __future__ import annotations

from collections.abc import Sequence

from shop.errors import InventoryError, OrderError
from shop.models import CartItem, Order
from shop.pricing import calculate_total
from shop.store import OrderStore


class CheckoutService:
    """Processes customer carts into persisted orders."""

    def __init__(self, store: OrderStore, tax_rate_bps: int = 0) -> None:
        self.store = store
        self.tax_rate_bps = tax_rate_bps
        self._counter = 0

    def checkout(self, customer_id: str, sku_quantities: Sequence[tuple[str, int]]) -> Order:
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
        return order

    def cancel_order(self, order_id: str) -> Order:
        order = self.store.get_order(order_id)
        if order.status == "CANCELLED":
            raise OrderError(f"Order {order_id} is already cancelled")
        order.status = "CANCELLED"
        self.store.save_order(order)
        return order
