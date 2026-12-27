"""OOP Domain Models and Pydantic Schemas for the Food Redistribution Engine.

Demonstrates Abstraction, Encapsulation, Inheritance, and Polymorphism:
- `FoodBatch` is an abstract base class encapsulating batch state and
  requiring subclasses to implement `calculate_risk_score()`.
- `CookedFoodBatch`, `DairyFoodBatch`, `FreshProduceBatch`, and
  `PackagedFoodBatch` override `calculate_risk_score()` with category-specific
  spoilage and temperature-risk heuristics.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


VALID_CATEGORIES = ("cooked", "dairy", "produce", "packaged")
VALID_STATUSES = ("PENDING", "COLLECTED", "COMPLETED", "CANCELLED")


class FoodBatch(ABC):
    """Abstract base class representing a surplus food batch."""

    def __init__(
        self,
        item_name: str,
        category: str,
        weight_kg: float,
        hours_to_expiry: float,
        storage_temp_c: float,
        halal: bool,
        allergens: list[str],
        donor_name: str,
        batch_id: Optional[int] = None,
        status: str = "PENDING",
        created_at: Optional[str] = None,
        sealed: bool = False,
        contaminated: bool = False,
    ) -> None:
        self._batch_id = batch_id
        self._item_name = item_name.strip()
        self._category = category.strip().lower()
        self._weight_kg = float(weight_kg)
        self._hours_to_expiry = float(hours_to_expiry)
        self._storage_temp_c = float(storage_temp_c)
        self._halal = bool(halal)
        self._sealed = sealed
        self._contaminated = contaminated
        self._allergens = [a.strip().lower() for a in allergens if a.strip()]
        self._donor_name = donor_name.strip()
        self.status = status
        self._created_at = created_at or datetime.now(timezone.utc).isoformat()

    @property
    def batch_id(self) -> Optional[int]:
        return self._batch_id

    @batch_id.setter
    def batch_id(self, value: int) -> None:
        self._batch_id = value

    @property
    def item_name(self) -> str:
        return self._item_name

    @property
    def category(self) -> str:
        return self._category

    @property
    def weight_kg(self) -> float:
        return self._weight_kg

    @property
    def hours_to_expiry(self) -> float:
        return self._hours_to_expiry

    @property
    def storage_temp_c(self) -> float:
        return self._storage_temp_c

    @property
    def halal(self) -> bool:
        return self._halal

    @property
    def sealed(self) -> bool:
        return self._sealed

    @property
    def contaminated(self) -> bool:
        return self._contaminated

    @property
    def allergens(self) -> list[str]:
        return list(self._allergens)

    @property
    def donor_name(self) -> str:
        return self._donor_name

    @property
    def status(self) -> str:
        return self._status

    @status.setter
    def status(self, new_status: str) -> None:
        normalized = new_status.strip().upper()
        if normalized not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{new_status}'. Must be one of {VALID_STATUSES}.")
        self._status = normalized

    @property
    def created_at(self) -> str:
        return self._created_at

    def advance_time(self, hours: float) -> float:
        """Decrement remaining shelf life as simulated time passes."""
        remaining = Decimal(str(self._hours_to_expiry)) - Decimal(str(hours))
        # Keep already-expired records inside the shared API range.
        self._hours_to_expiry = max(-720.0, float(remaining))
        return self._hours_to_expiry

    @abstractmethod
    def calculate_risk_score(self) -> float:
        """Return a spoilage/safety risk score from 0.0 (low) to 100.0 (critical)."""

    def to_prolog_payload(self) -> dict:
        """Build the JSON payload expected by SWI-Prolog's POST /evaluate."""
        return {
            "item_name": self._item_name,
            "category": self._category,
            "weight_kg": self._weight_kg,
            "hours_to_expiry": self._hours_to_expiry,
            "storage_temp_c": self._storage_temp_c,
            "halal": self._halal,
            "sealed": self._sealed,
            "contaminated": self._contaminated,
            "allergens": list(self._allergens),
            "donor_name": self._donor_name,
            "risk_score": self.calculate_risk_score(),
        }

    def to_dict(self) -> dict:
        """Serialize full domain object state for persistence or API responses."""
        return {
            "id": self._batch_id,
            "item_name": self._item_name,
            "category": self._category,
            "weight_kg": round(self._weight_kg, 2),
            "hours_to_expiry": round(self._hours_to_expiry, 2),
            "storage_temp_c": round(self._storage_temp_c, 2),
            "halal": self._halal,
            "sealed": self._sealed,
            "contaminated": self._contaminated,
            "allergens": list(self._allergens),
            "donor_name": self._donor_name,
            "risk_score": round(self.calculate_risk_score(), 2),
            "status": self._status,
            "created_at": self._created_at,
        }


class CookedFoodBatch(FoodBatch):
    """Prepared meals with strict cold-chain (<=5C) or hot-hold (>=60C) rules."""

    def calculate_risk_score(self) -> float:
        if self.contaminated or self._hours_to_expiry <= 0:
            return 100.0
        # Temperature danger zone (5C < T < 60C) rapidly increases microbial risk
        if 5.0 < self._storage_temp_c < 60.0:
            return 92.0
        # Short shelf-life urgency inside 6h window
        urgency = max(0.0, (6.0 - self._hours_to_expiry) / 6.0) * 65.0
        return round(min(99.0, 20.0 + urgency), 2)


class DairyFoodBatch(FoodBatch):
    """Chilled dairy products sensitive to temperatures above 4C."""

    def calculate_risk_score(self) -> float:
        if self.contaminated or self._hours_to_expiry <= 0:
            return 100.0
        if self._storage_temp_c > 4.0:
            excess = min(30.0, (self._storage_temp_c - 4.0) * 3.0)
            return round(min(98.0, 72.0 + excess), 2)
        urgency = max(0.0, (12.0 - self._hours_to_expiry) / 12.0) * 60.0
        return round(min(95.0, 18.0 + urgency), 2)


class FreshProduceBatch(FoodBatch):
    """Fruits and vegetables with moderate ambient tolerance (<=15C)."""

    def calculate_risk_score(self) -> float:
        if self.contaminated or self._hours_to_expiry <= 0:
            return 100.0
        temp_penalty = max(0.0, (self._storage_temp_c - 15.0) * 3.5)
        urgency = max(0.0, (24.0 - self._hours_to_expiry) / 24.0) * 50.0
        return round(min(99.0, 12.0 + urgency + temp_penalty), 2)


class PackagedFoodBatch(FoodBatch):
    """Shelf-stable or sealed packaged goods with lower baseline spoilage risk."""

    def calculate_risk_score(self) -> float:
        if self.contaminated or self._hours_to_expiry <= 0:
            return 100.0
        temp_penalty = max(0.0, (self._storage_temp_c - 35.0) * 2.5)
        urgency = max(0.0, (48.0 - self._hours_to_expiry) / 48.0) * 40.0
        return round(min(95.0, 5.0 + urgency + temp_penalty), 2)


_BATCH_CLASS_MAP: dict[str, type[FoodBatch]] = {
    "cooked": CookedFoodBatch,
    "dairy": DairyFoodBatch,
    "produce": FreshProduceBatch,
    "packaged": PackagedFoodBatch,
}


def create_food_batch(
    item_name: str,
    category: str,
    weight_kg: float,
    hours_to_expiry: float,
    storage_temp_c: float,
    halal: bool,
    allergens: list[str],
    donor_name: str,
    batch_id: Optional[int] = None,
    status: str = "PENDING",
    created_at: Optional[str] = None,
    sealed: bool = False,
    contaminated: bool = False,
) -> FoodBatch:
    """Factory function instantiating the appropriate FoodBatch subclass."""
    normalized_cat = category.strip().lower()
    cls = _BATCH_CLASS_MAP.get(normalized_cat)
    if cls is None:
        raise ValueError(
            f"Unsupported category '{category}'. Expected one of {VALID_CATEGORIES}."
        )
    return cls(
        item_name=item_name,
        category=normalized_cat,
        weight_kg=weight_kg,
        hours_to_expiry=hours_to_expiry,
        storage_temp_c=storage_temp_c,
        halal=halal,
        allergens=allergens,
        donor_name=donor_name,
        batch_id=batch_id,
        status=status,
        created_at=created_at,
        sealed=sealed,
        contaminated=contaminated,
    )


class Recipient:
    """Domain entity representing a charity, food bank, or compost facility."""

    def __init__(
        self,
        name: str,
        needs_halal: bool,
        has_cold_storage: bool,
        max_capacity_kg: float,
        blocked_allergens: list[str],
        recipient_type: str = "CHARITY",
        recipient_id: Optional[int] = None,
    ) -> None:
        self._id = recipient_id
        self._name = name.strip()
        self._needs_halal = bool(needs_halal)
        self._has_cold_storage = bool(has_cold_storage)
        self._max_capacity_kg = float(max_capacity_kg)
        self._blocked_allergens = [a.strip().lower() for a in blocked_allergens if a.strip()]
        self._recipient_type = recipient_type.strip().upper()

    def to_prolog_dict(self) -> dict:
        return {
            "name": self._name,
            "needs_halal": self._needs_halal,
            "has_cold_storage": self._has_cold_storage,
            "max_capacity_kg": self._max_capacity_kg,
            "blocked_allergens": list(self._blocked_allergens),
        }

    def to_dict(self) -> dict:
        return {
            "id": self._id,
            **self.to_prolog_dict(),
            "recipient_type": self._recipient_type,
        }


class DecisionRecord:
    """Audit record capturing a rule-engine decision for a food batch."""

    def __init__(
        self,
        batch_id: int,
        action: str,
        priority: str,
        matched_recipient: str,
        reason: str,
        evaluated_at: Optional[str] = None,
        decision_id: Optional[int] = None,
    ) -> None:
        self._id = decision_id
        self._batch_id = batch_id
        self._action = action
        self._priority = priority
        self._matched_recipient = matched_recipient
        self._reason = reason
        self._evaluated_at = evaluated_at or datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        return {
            "id": self._id,
            "batch_id": self._batch_id,
            "action": self._action,
            "priority": self._priority,
            "matched_recipient": self._matched_recipient,
            "reason": self._reason,
            "evaluated_at": self._evaluated_at,
        }


# ---------------------------------------------------------------------------
# Pydantic Request / Response Schemas
# ---------------------------------------------------------------------------

class FoodBatchCreate(BaseModel):
    item_name: str = Field(..., min_length=1, max_length=120)
    category: Literal["cooked", "dairy", "produce", "packaged"]
    weight_kg: float = Field(..., gt=0, le=5000)
    hours_to_expiry: float = Field(..., ge=-720, le=8760)
    storage_temp_c: float = Field(..., ge=-50, le=150)
    halal: bool = True
    sealed: bool = False
    contaminated: bool = False
    allergens: list[str] = Field(default_factory=list)
    donor_name: str = Field(..., min_length=1, max_length=120)

    @field_validator("item_name", "donor_name", mode="before")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Field cannot be blank.")
            return stripped
        return value

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("allergens", mode="before")
    @classmethod
    def _normalize_allergens(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [item.strip().lower() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip().lower() for item in value if str(item).strip()]
        raise ValueError("allergens must be a list of strings or comma-separated string.")


class StatusUpdateRequest(BaseModel):
    status: Literal["PENDING", "COLLECTED", "COMPLETED", "CANCELLED"]

    @field_validator("status", mode="before")
    @classmethod
    def _upper_status(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().upper()
        return value


class SimulateTimeRequest(BaseModel):
    hours: float = Field(default=1.0, gt=0, le=72)


class DecisionResponse(BaseModel):
    action: Literal["DONATE", "DISCOUNT", "COMPOST", "DISCARD"]
    priority: Literal["HIGH", "MEDIUM", "LOW"]
    matched_recipient: str
    reason: str


def _normalize_allergens_input(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip().lower() for item in value.split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item).strip().lower() for item in value if str(item).strip()]
    raise ValueError("blocked_allergens must be a list of strings or comma-separated string.")


class RecipientCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    needs_halal: bool = True
    has_cold_storage: bool = True
    max_capacity_kg: float = Field(..., gt=0, le=10000)
    blocked_allergens: list[str] = Field(default_factory=list)
    recipient_type: Literal["CHARITY", "COMPOST"] = "CHARITY"

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Recipient name cannot be blank.")
            return stripped
        return value

    @field_validator("blocked_allergens", mode="before")
    @classmethod
    def _norm_blocked(cls, value: object) -> list[str]:
        return _normalize_allergens_input(value)

    @field_validator("recipient_type", mode="before")
    @classmethod
    def _upper_type(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().upper()
        return value


class RecipientUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    needs_halal: Optional[bool] = None
    has_cold_storage: Optional[bool] = None
    max_capacity_kg: Optional[float] = Field(default=None, gt=0, le=10000)
    blocked_allergens: Optional[list[str]] = None
    recipient_type: Optional[Literal["CHARITY", "COMPOST"]] = None

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Recipient name cannot be blank.")
            return stripped
        return value

    @field_validator("blocked_allergens", mode="before")
    @classmethod
    def _norm_blocked(cls, value: object) -> Optional[list[str]]:
        if value is None:
            return None
        return _normalize_allergens_input(value)

    @field_validator("recipient_type", mode="before")
    @classmethod
    def _upper_type(cls, value: Optional[str]) -> Optional[str]:
        if isinstance(value, str):
            return value.strip().upper()
        return value
