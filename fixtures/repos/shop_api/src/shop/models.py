"""Data models for products, carts, orders, and promotions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price_cents: int
    stock: int
    taxable: bool = True


@dataclass(frozen=True)
class CartItem:
    sku: str
    quantity: int
    unit_price_cents: int
    taxable: bool = True


@dataclass(frozen=True)
class PromotionCode:
    code: str
    percent_off: int
    expires_at: datetime | None = None
    single_use: bool = False
    min_subtotal_cents: int = 0


@dataclass
class Order:
    order_id: str
    customer_id: str
    items: list[CartItem]
    subtotal_cents: int
    discount_cents: int
    tax_cents: int
    total_cents: int
    status: str = "CONFIRMED"
    promo_code: str | None = None
    notes: list[str] = field(default_factory=list)
