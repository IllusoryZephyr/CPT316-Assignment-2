"""Service & Integration Layer bridging FastAPI, OOP Models, SQLite, and SWI-Prolog."""

from __future__ import annotations

import os
from typing import Optional

import httpx

from database import DatabaseManager
from models import (
    DecisionRecord,
    FoodBatch,
    FoodBatchCreate,
    create_food_batch,
)


DEFAULT_PROLOG_URL = "http://127.0.0.1:8080"


class RuleEngineUnavailableError(Exception):
    """Raised when the SWI-Prolog HTTP server cannot be reached or times out."""


class BatchNotFoundError(Exception):
    """Raised when a requested food batch ID does not exist."""


class RuleEngineClient:
    """HTTP client communicating with the SWI-Prolog rule server."""

    def __init__(self, base_url: Optional[str] = None, timeout: float = 5.0) -> None:
        self.base_url = (base_url or os.environ.get("PROLOG_URL") or DEFAULT_PROLOG_URL).rstrip("/")
        self.timeout = timeout

    def health(self) -> dict:
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.get(f"{self.base_url}/health")
                resp.raise_for_status()
                return resp.json()
        except (httpx.RequestError, httpx.HTTPStatusError) as exc:
            raise RuleEngineUnavailableError(
                f"SWI-Prolog rule engine at {self.base_url}/health is unreachable: {exc}"
            ) from exc

    def evaluate(self, batch: FoodBatch, client: Optional[httpx.Client] = None) -> dict:
        payload = batch.to_prolog_payload()
        try:
            if client is not None:
                resp = client.post(f"{self.base_url}/evaluate", json=payload)
                resp.raise_for_status()
                return resp.json()
            with httpx.Client(timeout=self.timeout) as temp_client:
                resp = temp_client.post(f"{self.base_url}/evaluate", json=payload)
                resp.raise_for_status()
                return resp.json()
        except (httpx.RequestError, httpx.HTTPStatusError) as exc:
            raise RuleEngineUnavailableError(
                f"SWI-Prolog rule engine at {self.base_url}/evaluate is unreachable. "
                f"Please ensure server.pl is running. ({exc})"
            ) from exc


class FoodManagementService:
    """Coordinates OOP domain logic, Prolog rule evaluation, and SQLite persistence."""

    def __init__(
        self,
        db: Optional[DatabaseManager] = None,
        rule_client: Optional[RuleEngineClient] = None,
    ) -> None:
        self.db = db or DatabaseManager()
        self.rule_client = rule_client or RuleEngineClient()

    def _row_to_domain_batch(self, row: dict) -> FoodBatch:
        return create_food_batch(
            item_name=row["item_name"],
            category=row["category"],
            weight_kg=row["weight_kg"],
            hours_to_expiry=row["hours_to_expiry"],
            storage_temp_c=row["storage_temp_c"],
            halal=row["halal"],
            allergens=row["allergens"],
            donor_name=row["donor_name"],
            batch_id=row["id"],
            status=row["status"],
            created_at=row["created_at"],
        )

    def create_and_evaluate_batch(self, payload: FoodBatchCreate) -> dict:
        batch = create_food_batch(
            item_name=payload.item_name,
            category=payload.category,
            weight_kg=payload.weight_kg,
            hours_to_expiry=payload.hours_to_expiry,
            storage_temp_c=payload.storage_temp_c,
            halal=payload.halal,
            allergens=payload.allergens,
            donor_name=payload.donor_name,
        )
        # Call SWI-Prolog BEFORE inserting into SQLite so failed evaluations leave DB clean.
        decision_data = self.rule_client.evaluate(batch)

        batch_id = self.db.insert_batch(batch)
        decision = DecisionRecord(
            batch_id=batch_id,
            action=decision_data["action"],
            priority=decision_data["priority"],
            matched_recipient=decision_data["matched_recipient"],
            reason=decision_data["reason"],
        )
        self.db.insert_decision(decision)
        return self.db.get_batch_by_id(batch_id)  # type: ignore[return-value]

    def list_batches(self, status: Optional[str] = None) -> list[dict]:
        return self.db.get_all_batches_with_latest_decision(status=status)

    def get_batch(self, batch_id: int) -> dict:
        batch = self.db.get_batch_by_id(batch_id)
        if batch is None:
            raise BatchNotFoundError(f"Food batch #{batch_id} not found.")
        return batch

    def get_expiring_batches(self, within_hours: float = 4.0) -> list[dict]:
        return self.db.get_expiring_batches(within_hours=within_hours)

    def update_status(self, batch_id: int, status: str) -> dict:
        updated = self.db.update_batch_status(batch_id, status)
        if not updated:
            raise BatchNotFoundError(f"Food batch #{batch_id} not found.")
        return self.db.get_batch_by_id(batch_id)  # type: ignore[return-value]

    def re_evaluate_batch(self, batch_id: int) -> dict:
        existing = self.get_batch(batch_id)
        batch = self._row_to_domain_batch(existing)
        decision_data = self.rule_client.evaluate(batch)
        self.db.update_batch_expiry_and_risk(
            batch_id, batch.hours_to_expiry, batch.calculate_risk_score()
        )
        decision = DecisionRecord(
            batch_id=batch_id,
            action=decision_data["action"],
            priority=decision_data["priority"],
            matched_recipient=decision_data["matched_recipient"],
            reason=decision_data["reason"],
        )
        self.db.insert_decision(decision)
        return self.db.get_batch_by_id(batch_id)  # type: ignore[return-value]

    def simulate_time_passing(self, hours: float = 1.0) -> dict:
        """Advance time on all PENDING batches, recalculate risk, and re-evaluate via Prolog."""
        pending_rows = self.db.get_all_batches_with_latest_decision(status="PENDING")
        transitions: list[dict] = []
        urgent_alerts: list[dict] = []

        with httpx.Client(timeout=self.rule_client.timeout) as http_client:
            for row in pending_rows:
                previous_action = row.get("action")
                batch = self._row_to_domain_batch(row)
                new_hours = batch.advance_time(hours)
                new_risk = batch.calculate_risk_score()

                decision_data = self.rule_client.evaluate(batch, client=http_client)
                self.db.update_batch_expiry_and_risk(row["id"], new_hours, new_risk)
                decision = DecisionRecord(
                    batch_id=row["id"],
                    action=decision_data["action"],
                    priority=decision_data["priority"],
                    matched_recipient=decision_data["matched_recipient"],
                    reason=decision_data["reason"],
                )
                self.db.insert_decision(decision)

                if previous_action != decision_data["action"]:
                    transitions.append(
                        {
                            "batch_id": row["id"],
                            "item_name": row["item_name"],
                            "from_action": previous_action,
                            "to_action": decision_data["action"],
                            "new_hours_to_expiry": new_hours,
                            "reason": decision_data["reason"],
                        }
                    )
                if decision_data["priority"] == "HIGH":
                    urgent_alerts.append(
                        {
                            "batch_id": row["id"],
                            "item_name": row["item_name"],
                            "action": decision_data["action"],
                            "priority": decision_data["priority"],
                            "hours_to_expiry": new_hours,
                            "matched_recipient": decision_data["matched_recipient"],
                            "reason": decision_data["reason"],
                        }
                    )

        return {
            "simulated_hours": hours,
            "updated_count": len(pending_rows),
            "transitions": transitions,
            "urgent_alerts": urgent_alerts,
        }

    def get_summary(self) -> dict:
        return self.db.get_waste_summary()

    def list_recipients(self) -> list[dict]:
        return self.db.get_recipients_with_load()
