"""SQLite Persistence Layer for the Food Redistribution & Expiry Rule Engine."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from models import DecisionRecord, DecisionResponse, FoodBatch


DEFAULT_DB_PATH = Path(__file__).resolve().parent / "food_redistribution.db"
DESTINATION_TYPES = {"DONATE": "CHARITY", "COMPOST": "COMPOST"}

# Show the current recipient name in inventory. The audit history keeps the
# exact name returned by Prolog when the decision was made.
LATEST_BATCHES = """
    SELECT b.*, d.action, d.priority, COALESCE(r.name, d.matched_recipient) AS matched_recipient,
           d.reason, d.evaluated_at
    FROM food_batches b
    LEFT JOIN decisions d ON d.id = (SELECT MAX(id) FROM decisions WHERE batch_id = b.id)
    LEFT JOIN recipients r ON r.id = d.recipient_id
"""

DEFAULT_RECIPIENTS = [
    ("USM Student Food Bank", True, True, 15.0, ["peanuts", "tree_nuts"], "CHARITY"),
    ("Penang Soup Kitchen", True, True, 20.0, ["shellfish"], "CHARITY"),
    ("Komtar Community Shelter", False, True, 25.0, ["shellfish", "pork"], "CHARITY"),
    ("Sunshine Elderly Home", True, True, 12.0, ["peanuts", "dairy"], "CHARITY"),
    ("Desasiswa Dry Pantry", True, False, 30.0, [], "CHARITY"),
    ("USM Campus Compost Centre", False, False, 100.0, [], "COMPOST"),
]


class BatchChangedError(Exception):
    """Raised when a batch changes while its rule evaluation is in progress."""


class DuplicateRecipientError(Exception):
    """Raised when inserting or renaming a recipient collides with an existing name."""


class WeightSum:
    """Sum decimal kg values without rounding individual loads for display."""

    def __init__(self) -> None:
        self.total = Decimal(0)

    def step(self, weight: float) -> None:
        self.total += Decimal(str(weight))

    def finalize(self) -> float:
        return float(self.total)


class DatabaseManager:
    """Encapsulates all SQLite schema setup, queries, and transactions."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        resolved = db_path or os.environ.get("FOOD_DB_PATH") or DEFAULT_DB_PATH
        self.db_path = Path(resolved)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.create_aggregate("weight_sum", 1, WeightSum)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def init_db(self) -> None:
        """Seed defaults on first use without restoring intentionally deleted sites."""
        with closing(self._connect()) as conn, conn:
            new_recipients = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recipients'"
            ).fetchone() is None
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS food_batches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    weight_kg REAL NOT NULL,
                    hours_to_expiry REAL NOT NULL,
                    storage_temp_c REAL NOT NULL,
                    halal INTEGER NOT NULL,
                    sealed INTEGER NOT NULL DEFAULT 0,
                    contaminated INTEGER NOT NULL DEFAULT 0,
                    allergens_json TEXT NOT NULL DEFAULT '[]',
                    donor_name TEXT NOT NULL,
                    risk_score REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    matched_recipient TEXT NOT NULL,
                    recipient_id INTEGER REFERENCES recipients(id) ON DELETE SET NULL,
                    reason TEXT NOT NULL,
                    evaluated_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES food_batches(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS decisions_by_batch ON decisions(batch_id, id);

                CREATE TABLE IF NOT EXISTS recipients (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    needs_halal INTEGER NOT NULL,
                    has_cold_storage INTEGER NOT NULL,
                    max_capacity_kg REAL NOT NULL,
                    blocked_allergens_json TEXT NOT NULL DEFAULT '[]',
                    recipient_type TEXT NOT NULL DEFAULT 'CHARITY'
                );
                """
            )
            # Add the flags and backfill recipient IDs in one transaction on older databases.
            conn.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(food_batches)")}
            if "sealed" not in columns:
                conn.execute("ALTER TABLE food_batches ADD COLUMN sealed INTEGER NOT NULL DEFAULT 0")
            if "contaminated" not in columns:
                conn.execute("ALTER TABLE food_batches ADD COLUMN contaminated INTEGER NOT NULL DEFAULT 0")
            decision_columns = {row["name"] for row in conn.execute("PRAGMA table_info(decisions)")}
            if "recipient_id" not in decision_columns:
                conn.execute(
                    "ALTER TABLE decisions ADD COLUMN recipient_id INTEGER REFERENCES recipients(id) ON DELETE SET NULL"
                )
                for action, recipient_type in DESTINATION_TYPES.items():
                    conn.execute(
                        """
                        UPDATE decisions SET recipient_id = (
                            SELECT id FROM recipients WHERE name = decisions.matched_recipient AND recipient_type = ?
                        ) WHERE action = ?
                        """,
                        (recipient_type, action),
                    )
        if new_recipients:
            self.seed_recipients()

    def seed_recipients(self) -> None:
        """Insert default recipients/facilities idempotently."""
        with closing(self._connect()) as conn, conn:
            for name, needs_halal, has_cold, max_cap, blocked, rec_type in DEFAULT_RECIPIENTS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO recipients
                        (name, needs_halal, has_cold_storage, max_capacity_kg, blocked_allergens_json, recipient_type)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (name, int(needs_halal), int(has_cold), max_cap, json.dumps(blocked), rec_type),
                )

    def clear_all_data(self) -> None:
        """Remove all food_batches and decisions."""
        with closing(self._connect()) as conn, conn:
            self._clear_batch_data(conn)

    @staticmethod
    def _clear_batch_data(conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM decisions;")
        conn.execute("DELETE FROM food_batches;")
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('food_batches', 'decisions');")

    def insert_batch(self, batch: FoodBatch) -> int:
        with closing(self._connect()) as conn, conn:
            batch_id = self._insert_batch(conn, batch)
        batch.batch_id = batch_id
        return batch_id

    @staticmethod
    def _insert_batch(conn: sqlite3.Connection, batch: FoodBatch) -> int:
        now = datetime.now(timezone.utc).isoformat()
        cur = conn.execute(
            """
            INSERT INTO food_batches
                (item_name, category, weight_kg, hours_to_expiry, storage_temp_c,
                 halal, sealed, contaminated, allergens_json, donor_name, risk_score, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch.item_name,
                batch.category,
                batch.weight_kg,
                batch.hours_to_expiry,
                batch.storage_temp_c,
                int(batch.halal),
                int(batch.sealed),
                int(batch.contaminated),
                json.dumps(batch.allergens),
                batch.donor_name,
                batch.calculate_risk_score(),
                batch.status,
                batch.created_at,
                now,
            ),
        )
        return int(cur.lastrowid)

    def insert_decision(self, decision: DecisionRecord) -> int:
        with closing(self._connect()) as conn, conn:
            return self._insert_decision(conn, decision)

    @staticmethod
    def _insert_decision(conn: sqlite3.Connection, decision: DecisionRecord) -> int:
        d = decision.to_dict()
        cur = conn.execute(
            """
            INSERT INTO decisions
                (batch_id, action, priority, matched_recipient, reason, evaluated_at, recipient_id)
            VALUES (?, ?, ?, ?, ?, ?, (SELECT id FROM recipients WHERE name = ? AND recipient_type = ?))
            """,
            (
                d["batch_id"],
                d["action"],
                d["priority"],
                d["matched_recipient"],
                d["reason"],
                d["evaluated_at"],
                d["matched_recipient"],
                DESTINATION_TYPES.get(d["action"]),
            ),
        )
        return int(cur.lastrowid)

    def insert_evaluated_batch(self, batch: FoodBatch, decision: DecisionResponse) -> int:
        with closing(self._connect()) as conn, conn:
            batch_id = self._insert_batch_with_decision(conn, batch, decision)
            if batch.status == "PENDING":
                self._check_capacity(conn, {(decision.action, decision.matched_recipient)})
        batch.batch_id = batch_id
        return batch_id

    def _insert_batch_with_decision(
        self, conn: sqlite3.Connection, batch: FoodBatch, decision: DecisionResponse
    ) -> int:
        batch_id = self._insert_batch(conn, batch)
        self._insert_decision(conn, DecisionRecord(batch_id=batch_id, **decision.model_dump()))
        return batch_id

    def replace_evaluated_batches(self, batches: list[tuple[FoodBatch, DecisionResponse]]) -> list[int]:
        """Replace the demo batches and their decisions as a single transaction."""
        with closing(self._connect()) as conn, conn:
            self._clear_batch_data(conn)
            ids = [self._insert_batch_with_decision(conn, batch, decision) for batch, decision in batches]
            self._check_capacity(conn, {
                (d.action, d.matched_recipient) for batch, d in batches if batch.status == "PENDING"
            })
            return ids

    @staticmethod
    def _row_to_batch_dict(row: sqlite3.Row, *, for_display: bool = True) -> dict:
        batch = {
            "id": row["id"],
            "item_name": row["item_name"],
            "category": row["category"],
            "weight_kg": float(row["weight_kg"]),
            "hours_to_expiry": float(row["hours_to_expiry"]),
            "storage_temp_c": float(row["storage_temp_c"]),
            "halal": bool(row["halal"]),
            "sealed": bool(row["sealed"]),
            "contaminated": bool(row["contaminated"]),
            "allergens": json.loads(row["allergens_json"]),
            "donor_name": row["donor_name"],
            "risk_score": float(row["risk_score"]),
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "action": row["action"],
            "priority": row["priority"],
            "matched_recipient": row["matched_recipient"],
            "reason": row["reason"],
            "evaluated_at": row["evaluated_at"],
        }
        if for_display:
            for field in ("weight_kg", "hours_to_expiry", "storage_temp_c", "risk_score"):
                batch[field] = round(batch[field], 2)
        return batch

    def get_all_batches_with_latest_decision(
        self, status: Optional[str] = None, *, for_display: bool = True
    ) -> list[dict]:
        query = LATEST_BATCHES
        params: tuple = ()
        if status:
            query += " WHERE b.status = ?"
            params = (status.strip().upper(),)
        query += " ORDER BY b.id DESC"

        with closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_batch_dict(r, for_display=for_display) for r in rows]

    def get_batch_by_id(self, batch_id: int, *, for_display: bool = True) -> Optional[dict]:
        with closing(self._connect()) as conn:
            row = conn.execute(LATEST_BATCHES + " WHERE b.id = ?", (batch_id,)).fetchone()
            if row is None:
                return None
            result = self._row_to_batch_dict(row, for_display=for_display)
            history_rows = conn.execute(
                "SELECT * FROM decisions WHERE batch_id = ? ORDER BY id DESC",
                (batch_id,),
            ).fetchall()
            result["decision_history"] = [dict(h) for h in history_rows]
            return result

    def get_expiring_batches(self, within_hours: float = 4.0) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                LATEST_BATCHES + """
                WHERE b.status = 'PENDING'
                  AND (b.hours_to_expiry <= ? OR d.priority = 'HIGH')
                ORDER BY b.hours_to_expiry ASC, b.id DESC
                """,
                (within_hours,),
            ).fetchall()
            return [self._row_to_batch_dict(r) for r in rows]

    def update_batch_status(self, batch_id: int, status: str) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE food_batches SET status = ?, updated_at = ? WHERE id = ?",
                (status.strip().upper(), now, batch_id),
            )
            if cur.rowcount and status.strip().upper() == "PENDING":
                latest = conn.execute(
                    """
                    SELECT d.action, r.name AS matched_recipient
                    FROM decisions d LEFT JOIN recipients r ON r.id = d.recipient_id
                    WHERE d.batch_id = ? ORDER BY d.id DESC LIMIT 1
                    """,
                    (batch_id,),
                ).fetchone()
                if latest:
                    self._check_capacity(conn, {(latest["action"], latest["matched_recipient"])})
            return cur.rowcount > 0

    def update_batch_expiry_and_risk(
        self, batch_id: int, hours_to_expiry: float, risk_score: float
    ) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE food_batches
                SET hours_to_expiry = ?, risk_score = ?, updated_at = ?
                WHERE id = ?
                """,
                (hours_to_expiry, risk_score, now, batch_id),
            )
            return cur.rowcount > 0

    def apply_evaluations(
        self, evaluations: list[tuple[FoodBatch, str, DecisionResponse]]
    ) -> None:
        """Save staged evaluations only if their batches still match the original versions."""
        if not evaluations:
            return

        now = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as conn, conn:
            for batch, expected_updated_at, decision in evaluations:
                batch_id = batch.batch_id
                if batch_id is None:
                    raise ValueError("Cannot update a batch without an ID.")
                updated = conn.execute(
                    """
                    UPDATE food_batches
                    SET hours_to_expiry = ?, risk_score = ?, updated_at = ?
                    WHERE id = ? AND updated_at = ? AND status = ?
                    """,
                    (
                        batch.hours_to_expiry,
                        batch.calculate_risk_score(),
                        now,
                        batch_id,
                        expected_updated_at,
                        batch.status,
                    ),
                )
                if updated.rowcount != 1:
                    raise BatchChangedError(f"Food batch #{batch_id} changed during evaluation. Please retry.")
                self._insert_decision(conn, DecisionRecord(batch_id=batch_id, **decision.model_dump()))
            self._check_capacity(conn, {
                (d.action, d.matched_recipient) for batch, _, d in evaluations if batch.status == "PENDING"
            })

    def get_waste_summary(self) -> dict:
        actions = ("DONATE", "DISCOUNT", "COMPOST", "DISCARD")
        by_action = {a: {"action": a, "weight_kg": 0.0, "count": 0} for a in actions}

        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT
                    d.action AS action,
                    COUNT(b.id) AS batch_count,
                    COALESCE(SUM(b.weight_kg), 0.0) AS total_kg
                FROM food_batches b
                JOIN decisions d
                    ON d.id = (
                        SELECT d2.id FROM decisions d2
                        WHERE d2.batch_id = b.id
                        ORDER BY d2.id DESC
                        LIMIT 1
                    )
                GROUP BY d.action
                """
            ).fetchall()

            urgent_row = conn.execute(
                """
                SELECT COUNT(*) AS urgent_count
                FROM food_batches b
                JOIN decisions d
                    ON d.id = (
                        SELECT d2.id FROM decisions d2
                        WHERE d2.batch_id = b.id
                        ORDER BY d2.id DESC
                        LIMIT 1
                    )
                WHERE b.status = 'PENDING' AND d.priority = 'HIGH'
                """
            ).fetchone()

        total_kg = 0.0
        total_batches = 0
        for row in rows:
            act = row["action"]
            kg = float(row["total_kg"])
            cnt = int(row["batch_count"])
            if act in by_action:
                by_action[act]["weight_kg"] = round(kg, 2)
                by_action[act]["count"] = cnt
            total_kg += kg
            total_batches += cnt

        return {
            "total_batches": total_batches,
            "total_weight_kg": round(total_kg, 2),
            "urgent_pending_count": int(urgent_row["urgent_count"]) if urgent_row else 0,
            "by_action": by_action,
            "breakdown": list(by_action.values()),
        }

    @staticmethod
    def _recipient_rows(
        conn: sqlite3.Connection, *, recipient_id: Optional[int] = None,
        exclude_batch_id: Optional[int] = None, include_load: bool = True,
    ) -> list[sqlite3.Row]:
        """Use one snapshot for the dashboard, charities and compost facilities."""
        return conn.execute(
            """
            WITH pending AS (
                SELECT d.recipient_id, d.action, weight_sum(b.weight_kg) AS load_kg
                FROM food_batches b
                JOIN decisions d ON d.id = (
                    SELECT MAX(id) FROM decisions WHERE batch_id = b.id
                )
                WHERE ? AND b.status = 'PENDING' AND b.id IS NOT ?
                  AND d.recipient_id IS NOT NULL
                GROUP BY d.recipient_id, d.action
            )
            SELECT r.*, COALESCE(p.load_kg, 0.0) AS current_load_kg
            FROM recipients r
            LEFT JOIN pending p ON p.recipient_id = r.id
                AND p.action = CASE r.recipient_type
                    WHEN 'CHARITY' THEN 'DONATE' WHEN 'COMPOST' THEN 'COMPOST' END
            WHERE (? IS NULL OR r.id = ?)
            ORDER BY r.id
            """,
            (include_load, exclude_batch_id, recipient_id, recipient_id),
        ).fetchall()

    def _check_capacity(self, conn: sqlite3.Connection, assignments: set[tuple[str, str]]) -> None:
        """Reject stale Prolog matches before committing a concurrent write."""
        targets = {
            (DESTINATION_TYPES[action], name) for action, name in assignments if action in DESTINATION_TYPES
        }
        if not targets:
            return
        available = {
            (row["recipient_type"], row["name"]) for row in self._recipient_rows(conn)
            if row["current_load_kg"] <= row["max_capacity_kg"]
        }
        if not targets.issubset(available):
            raise BatchChangedError("Recipient availability changed during evaluation. Please retry.")

    @staticmethod
    def _recipient_for_display(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "name": row["name"],
            "needs_halal": bool(row["needs_halal"]),
            "has_cold_storage": bool(row["has_cold_storage"]),
            "max_capacity_kg": row["max_capacity_kg"],
            "blocked_allergens": json.loads(row["blocked_allergens_json"]),
            "recipient_type": row["recipient_type"],
            "current_assigned_kg": round(row["current_load_kg"], 2),
        }

    def get_recipients_with_load(self) -> list[dict]:
        with closing(self._connect()) as conn:
            return [self._recipient_for_display(row) for row in self._recipient_rows(conn)]

    def get_recipient_by_id(self, recipient_id: int) -> Optional[dict]:
        with closing(self._connect()) as conn:
            rows = self._recipient_rows(conn, recipient_id=recipient_id)
            return self._recipient_for_display(rows[0]) if rows else None

    def get_recipients_for_prolog(
        self, *, exclude_batch_id: Optional[int] = None, include_load: bool = True,
    ) -> tuple[list[dict], list[dict]]:
        """Return unrounded capacity data in the configured matching order."""
        with closing(self._connect()) as conn:
            rows = self._recipient_rows(
                conn, exclude_batch_id=exclude_batch_id, include_load=include_load,
            )
        charities, facilities = [], []
        for row in rows:
            capacity = {
                "name": row["name"],
                "max_capacity_kg": row["max_capacity_kg"],
                "current_load_kg": row["current_load_kg"],
            }
            if row["recipient_type"] == "CHARITY":
                charities.append({
                    **capacity,
                    "needs_halal": bool(row["needs_halal"]),
                    "has_cold_storage": bool(row["has_cold_storage"]),
                    "blocked_allergens": json.loads(row["blocked_allergens_json"]),
                })
            elif row["recipient_type"] == "COMPOST":
                facilities.append(capacity)
        return charities, facilities

    def get_charity_recipients_for_prolog(self) -> list[dict]:
        return self.get_recipients_for_prolog()[0]

    def get_compost_facilities_for_prolog(self) -> list[dict]:
        return self.get_recipients_for_prolog()[1]

    def insert_recipient(
        self,
        name: str,
        needs_halal: bool,
        has_cold_storage: bool,
        max_capacity_kg: float,
        blocked_allergens: list[str],
        recipient_type: str = "CHARITY",
    ) -> int:
        try:
            with closing(self._connect()) as conn, conn:
                cur = conn.execute(
                    """
                    INSERT INTO recipients
                        (name, needs_halal, has_cold_storage, max_capacity_kg, blocked_allergens_json, recipient_type)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name.strip(),
                        int(needs_halal),
                        int(has_cold_storage),
                        float(max_capacity_kg),
                        json.dumps(blocked_allergens),
                        recipient_type.strip().upper(),
                    ),
                )
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise DuplicateRecipientError(f"Recipient '{name}' already exists.") from exc

    def update_recipient(self, recipient_id: int, updates: dict) -> bool:
        if not updates:
            return self.get_recipient_by_id(recipient_id) is not None

        column_map = {
            "name": ("name", lambda v: v.strip()),
            "needs_halal": ("needs_halal", int),
            "has_cold_storage": ("has_cold_storage", int),
            "max_capacity_kg": ("max_capacity_kg", float),
            "blocked_allergens": ("blocked_allergens_json", json.dumps),
            "recipient_type": ("recipient_type", lambda v: v.strip().upper()),
        }
        set_clauses: list[str] = []
        values: list[object] = []
        for field, raw_val in updates.items():
            if field in column_map:
                col, transform = column_map[field]
                set_clauses.append(f"{col} = ?")
                values.append(transform(raw_val))

        if not set_clauses:
            return self.get_recipient_by_id(recipient_id) is not None

        values.append(recipient_id)
        try:
            with closing(self._connect()) as conn, conn:
                cur = conn.execute(
                    f"UPDATE recipients SET {', '.join(set_clauses)} WHERE id = ?",
                    tuple(values),
                )
                return cur.rowcount > 0
        except sqlite3.IntegrityError as exc:
            raise DuplicateRecipientError(
                f"Recipient '{updates.get('name', '')}' already exists."
            ) from exc

    def delete_recipient(self, recipient_id: int) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM recipients WHERE id = ?", (recipient_id,))
            return cur.rowcount > 0
