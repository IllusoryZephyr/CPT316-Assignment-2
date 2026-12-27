"""Service & Integration Layer bridging FastAPI, OOP Models, SQLite, and SWI-Prolog."""

from __future__ import annotations

import os
from contextlib import nullcontext
from decimal import Decimal
from typing import Optional

import httpx
from pydantic import ValidationError

from database import DatabaseManager
from models import (
    DecisionResponse,
    FoodBatch,
    FoodBatchCreate,
    RecipientCreate,
    RecipientUpdate,
    create_food_batch,
)


DEFAULT_PROLOG_URL = "http://127.0.0.1:8080"


class RuleEngineUnavailableError(Exception):
    """Raised when the SWI-Prolog HTTP server cannot be reached or times out."""


class RuleEngineResponseError(Exception):
    """Raised when SWI-Prolog returns an invalid decision or rejects a request."""


class BatchNotFoundError(Exception):
    """Raised when a requested food batch ID does not exist."""


class RecipientNotFoundError(Exception):
    """Raised when a requested recipient ID does not exist."""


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
                result = resp.json()
                if not isinstance(result, dict) or result.get("status") != "ok":
                    raise ValueError("Expected an OK health response.")
                return result
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError) as exc:
            raise RuleEngineUnavailableError(
                f"SWI-Prolog rule engine at {self.base_url}/health is unreachable: {exc}"
            ) from exc

    def evaluate(
        self,
        batch: FoodBatch,
        recipients: list[dict],
        client: Optional[httpx.Client] = None,
        *,
        compost_facilities: Optional[list[dict]] = None,
    ) -> DecisionResponse:
        url = f"{self.base_url}/evaluate"
        payload = batch.to_prolog_payload()
        payload["recipients"] = recipients
        if compost_facilities is not None:
            payload["compost_facilities"] = compost_facilities
        try:
            client_context = httpx.Client(timeout=self.timeout) if client is None else nullcontext(client)
            with client_context as http_client:
                resp = http_client.post(url, json=payload, timeout=self.timeout)
        except httpx.RequestError as exc:
            raise RuleEngineUnavailableError(
                f"SWI-Prolog rule engine at {url} is unreachable. "
                f"Please ensure server.pl is running. ({exc})"
            ) from exc

        if resp.status_code in (503, 504):
            raise RuleEngineUnavailableError(
                f"SWI-Prolog rule engine at {url} returned HTTP {resp.status_code}."
            )
        if not resp.is_success:
            raise RuleEngineResponseError(
                f"SWI-Prolog returned HTTP {resp.status_code} while evaluating the batch."
            )
        try:
            return DecisionResponse.model_validate_json(resp.content)
        except ValidationError as exc:
            errors = exc.errors()
            if errors[0]["type"] == "json_invalid":
                raise RuleEngineResponseError("SWI-Prolog returned malformed JSON.") from exc
            fields = ", ".join(
                dict.fromkeys(".".join(map(str, error["loc"])) or "body" for error in errors)
            )
            raise RuleEngineResponseError(
                f"SWI-Prolog returned an invalid decision. Check the response fields: {fields}."
            ) from exc


def reserve_pending_capacity(
    batch: FoodBatch, decision: DecisionResponse, charities: list[dict], facilities: list[dict],
) -> None:
    """Account for a staged decision before the next Prolog call in the same transaction."""
    if batch.status != "PENDING":
        return
    destinations = {"DONATE": charities, "COMPOST": facilities}
    for destination in destinations.get(decision.action, []):
        if destination["name"] == decision.matched_recipient:
            load = Decimal(str(destination["current_load_kg"])) + Decimal(str(batch.weight_kg))
            destination["current_load_kg"] = float(load)
            break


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
            sealed=row["sealed"],
            contaminated=row["contaminated"],
            allergens=row["allergens"],
            donor_name=row["donor_name"],
            batch_id=row["id"],
            status=row["status"],
            created_at=row["created_at"],
        )

    def create_and_evaluate_batch(self, payload: FoodBatchCreate) -> dict:
        batch = create_food_batch(**payload.model_dump())
        recipients, compost_facilities = self.db.get_recipients_for_prolog()
        decision = self.rule_client.evaluate(
            batch,
            recipients=recipients,
            compost_facilities=compost_facilities,
        )
        batch_id = self.db.insert_evaluated_batch(batch, decision)
        return self.get_batch(batch_id)

    def list_batches(self, status: Optional[str] = None) -> list[dict]:
        return self.db.get_all_batches_with_latest_decision(status=status)

    def get_batch(self, batch_id: int, *, for_display: bool = True) -> dict:
        batch = self.db.get_batch_by_id(batch_id, for_display=for_display)
        if batch is None:
            raise BatchNotFoundError(f"Food batch #{batch_id} not found.")
        return batch

    def get_expiring_batches(self, within_hours: float = 4.0) -> list[dict]:
        return self.db.get_expiring_batches(within_hours=within_hours)

    def update_status(self, batch_id: int, status: str) -> dict:
        updated = self.db.update_batch_status(batch_id, status)
        if not updated:
            raise BatchNotFoundError(f"Food batch #{batch_id} not found.")
        return self.get_batch(batch_id)

    def re_evaluate_batch(self, batch_id: int) -> dict:
        existing = self.get_batch(batch_id, for_display=False)
        batch = self._row_to_domain_batch(existing)
        recipients, compost_facilities = self.db.get_recipients_for_prolog(exclude_batch_id=batch_id)
        decision = self.rule_client.evaluate(
            batch,
            recipients=recipients,
            compost_facilities=compost_facilities,
        )
        self.db.apply_evaluations([(batch, existing["updated_at"], decision)])
        return self.get_batch(batch_id)

    def simulate_time_passing(self, hours: float = 1.0) -> dict:
        """Advance time on all PENDING batches, recalculate risk, and re-evaluate via Prolog."""
        pending_rows = self.db.get_all_batches_with_latest_decision(
            status="PENDING", for_display=False
        )
        # Rebuild all pending reservations together. Earlier expiry wins, with
        # the oldest batch first for ties. No previous load is counted twice.
        pending_rows.sort(key=lambda row: (row["hours_to_expiry"], row["id"]))
        recipients, compost_facilities = self.db.get_recipients_for_prolog(include_load=False)
        evaluations: list[tuple[FoodBatch, str, DecisionResponse]] = []
        transitions: list[dict] = []
        urgent_alerts: list[dict] = []

        with httpx.Client(timeout=self.rule_client.timeout) as http_client:
            for row in pending_rows:
                previous_action = row.get("action")
                batch = self._row_to_domain_batch(row)
                new_hours = round(batch.advance_time(hours), 2)
                decision = self.rule_client.evaluate(
                    batch,
                    recipients=recipients,
                    compost_facilities=compost_facilities,
                    client=http_client,
                )
                reserve_pending_capacity(batch, decision, recipients, compost_facilities)
                evaluations.append((batch, row["updated_at"], decision))

                if previous_action != decision.action:
                    transitions.append(
                        {
                            "batch_id": row["id"],
                            "item_name": row["item_name"],
                            "from_action": previous_action,
                            "to_action": decision.action,
                            "new_hours_to_expiry": new_hours,
                            "reason": decision.reason,
                        }
                    )
                if decision.priority == "HIGH":
                    urgent_alerts.append(
                        {
                            "batch_id": row["id"],
                            "item_name": row["item_name"],
                            "action": decision.action,
                            "priority": decision.priority,
                            "hours_to_expiry": new_hours,
                            "matched_recipient": decision.matched_recipient,
                            "reason": decision.reason,
                        }
                    )

        self.db.apply_evaluations(evaluations)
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

    def get_recipient(self, recipient_id: int) -> dict:
        recipient = self.db.get_recipient_by_id(recipient_id)
        if recipient is None:
            raise RecipientNotFoundError(f"Recipient #{recipient_id} not found.")
        return recipient

    def create_recipient(self, payload: RecipientCreate) -> dict:
        recipient_id = self.db.insert_recipient(**payload.model_dump())
        return self.get_recipient(recipient_id)

    def update_recipient(self, recipient_id: int, payload: RecipientUpdate) -> dict:
        updates = payload.model_dump(exclude_unset=True)
        updated = self.db.update_recipient(recipient_id, updates)
        if not updated:
            raise RecipientNotFoundError(f"Recipient #{recipient_id} not found.")
        return self.get_recipient(recipient_id)

    def delete_recipient(self, recipient_id: int) -> dict:
        existing = self.get_recipient(recipient_id)
        self.db.delete_recipient(recipient_id)
        return {"deleted": True, "id": recipient_id, "name": existing["name"]}
