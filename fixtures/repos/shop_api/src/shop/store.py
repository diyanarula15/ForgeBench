"""In-memory and SQLite-compatible catalog and order persistence."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from shop.errors import InventoryError, OrderError
from shop.models import Order, Product, PromotionCode


class OrderStore:
    """Tracks products, persisted orders, and registered promotion codes."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._products: dict[str, Product] = {}
        self._orders: dict[str, Order] = {}
        self._promotions: dict[str, PromotionCode] = {}
        self._redeemed_codes: set[str] = set()
        self._db_path = db_path
        if db_path is not None:
            self._init_db(db_path)

    def _init_db(self, db_path: Path) -> None:
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    subtotal_cents INTEGER NOT NULL,
                    discount_cents INTEGER NOT NULL,
                    tax_cents INTEGER NOT NULL,
                    total_cents INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    promo_code TEXT
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

    def add_product(self, product: Product) -> None:
        self._products[product.sku] = product

    def get_product(self, sku: str) -> Product:
        if sku not in self._products:
            raise InventoryError(f"Unknown SKU: {sku}")
        return self._products[sku]

    def reserve_stock(self, sku: str, quantity: int) -> None:
        product = self.get_product(sku)
        if quantity <= 0:
            raise InventoryError("Reservation quantity must be positive")
        if product.stock < quantity:
            raise InventoryError(f"Insufficient stock for {sku}: have {product.stock}, need {quantity}")
        self._products[sku] = Product(
            sku=product.sku,
            name=product.name,
            price_cents=product.price_cents,
            stock=product.stock - quantity,
            taxable=product.taxable,
        )

    def register_promotion(self, promo: PromotionCode) -> None:
        self._promotions[promo.code.strip().upper()] = promo

    def get_promotion(self, code: str) -> PromotionCode | None:
        return self._promotions.get(code.strip().upper())

    def is_code_redeemed(self, code: str) -> bool:
        return code.strip().upper() in self._redeemed_codes

    def mark_code_redeemed(self, code: str) -> None:
        self._redeemed_codes.add(code.strip().upper())

    def save_order(self, order: Order) -> None:
        self._orders[order.order_id] = order
        if self._db_path is not None:
            conn = sqlite3.connect(str(self._db_path))
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO orders
                    (order_id, customer_id, subtotal_cents, discount_cents, tax_cents, total_cents, status, promo_code)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        order.order_id,
                        order.customer_id,
                        order.subtotal_cents,
                        order.discount_cents,
                        order.tax_cents,
                        order.total_cents,
                        order.status,
                        order.promo_code,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_order(self, order_id: str) -> Order:
        if order_id not in self._orders:
            raise OrderError(f"Order not found: {order_id}")
        return self._orders[order_id]

    def list_orders(self, customer_id: str | None = None) -> list[Order]:
        orders = list(self._orders.values())
        if customer_id is not None:
            return [order for order in orders if order.customer_id == customer_id]
        return orders
