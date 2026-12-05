"""Domain error types for the shop backend."""

from __future__ import annotations


class ShopError(Exception):
    """Base error for shop operations."""


class PricingError(ShopError):
    """Raised when pricing inputs are invalid."""


class InventoryError(ShopError):
    """Raised when stock cannot satisfy an order."""


class OrderError(ShopError):
    """Raised when order lookup or state transition fails."""


class PromotionError(ShopError):
    """Raised when a promotional code is invalid, expired, or exhausted."""
