"""SQLite Persistence Layer for the Food Redistribution & Expiry Rule Engine."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from models import DecisionRecord, DecisionResponse, FoodBatch


DEFAULT_DB_PATH = Path(__file__).resolve().parent / "food_redistribution.db"

DEFAULT_RECIPIENTS = [
    ("USM Student Food Bank", True, True, 15.0, ["peanuts", "tree_nuts"]),
    ("Penang Soup Kitchen", True, True, 20.0, ["shellfish"]),
    ("Komtar Community Shelter", False, True, 25.0, ["shellfish", "pork"]),
    ("Sunshine Elderly Home", True, True, 12.0, ["peanuts", "dairy"]),
    ("Desasiswa Dry Pantry", True, False, 30.0, []),
    ("USM Campus Compost Centre", False, False, 100.0, []),
]


class BatchChangedError(Exception):
    """Raised when a batch changes while its rule evaluation is in progress."""


class DatabaseManager:
    """Encapsulates all SQLite schema setup, queries, and transactions."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        resolved = db_path or os.environ.get("FOOD_DB_PATH") or DEFAULT_DB_PATH
        self.db_path = Path(resolved)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def init_db(self) -> None:
        """Create tables if they do not exist and seed default recipients."""
        with closing(self._connect()) as conn, conn:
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
                    reason TEXT NOT NULL,
                    evaluated_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES food_batches(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS recipients (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    needs_halal INTEGER NOT NULL,
                    has_cold_storage INTEGER NOT NULL,
                    max_capacity_kg REAL NOT NULL,
                    blocked_allergens_json TEXT NOT NULL DEFAULT '[]'
                );
                """
            )
        self.seed_recipients()

    def seed_recipients(self) -> None:
        """Insert default recipients/facilities idempotently."""
        with closing(self._connect()) as conn, conn:
            for name, needs_halal, has_cold, max_cap, blocked in DEFAULT_RECIPIENTS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO recipients
                        (name, needs_halal, has_cold_storage, max_capacity_kg, blocked_allergens_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (name, int(needs_halal), int(has_cold), max_cap, json.dumps(blocked)),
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
                 halal, allergens_json, donor_name, risk_score, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch.item_name,
                batch.category,
                batch.weight_kg,
                batch.hours_to_expiry,
                batch.storage_temp_c,
                int(batch.halal),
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
                (batch_id, action, priority, matched_recipient, reason, evaluated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                d["batch_id"],
                d["action"],
                d["priority"],
                d["matched_recipient"],
                d["reason"],
                d["evaluated_at"],
            ),
        )
        return int(cur.lastrowid)

    def insert_evaluated_batch(self, batch: FoodBatch, decision: DecisionResponse) -> int:
        with closing(self._connect()) as conn, conn:
            batch_id = self._insert_batch_with_decision(conn, batch, decision)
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
            return [self._insert_batch_with_decision(conn, batch, decision) for batch, decision in batches]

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
        query = """
            SELECT
                b.*,
                d.action,
                d.priority,
                d.matched_recipient,
                d.reason,
                d.evaluated_at
            FROM food_batches b
            LEFT JOIN decisions d
                ON d.id = (
                    SELECT d2.id FROM decisions d2
                    WHERE d2.batch_id = b.id
                    ORDER BY d2.id DESC
                    LIMIT 1
                )
        """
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
            row = conn.execute(
                """
                SELECT
                    b.*,
                    d.action,
                    d.priority,
                    d.matched_recipient,
                    d.reason,
                    d.evaluated_at
                FROM food_batches b
                LEFT JOIN decisions d
                    ON d.id = (
                        SELECT d2.id FROM decisions d2
                        WHERE d2.batch_id = b.id
                        ORDER BY d2.id DESC
                        LIMIT 1
                    )
                WHERE b.id = ?
                """,
                (batch_id,),
            ).fetchone()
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
                """
                SELECT
                    b.*,
                    d.action,
                    d.priority,
                    d.matched_recipient,
                    d.reason,
                    d.evaluated_at
                FROM food_batches b
                LEFT JOIN decisions d
                    ON d.id = (
                        SELECT d2.id FROM decisions d2
                        WHERE d2.batch_id = b.id
                        ORDER BY d2.id DESC
                        LIMIT 1
                    )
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

    def get_recipients_with_load(self) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT
                    r.*,
                    COALESCE(SUM(
                        CASE WHEN b.status = 'PENDING' AND d.matched_recipient = r.name
                        THEN b.weight_kg ELSE 0 END
                    ), 0.0) AS current_assigned_kg
                FROM recipients r
                LEFT JOIN decisions d
                    ON d.matched_recipient = r.name
                    AND d.id = (
                        SELECT d2.id FROM decisions d2
                        WHERE d2.batch_id = d.batch_id
                        ORDER BY d2.id DESC
                        LIMIT 1
                    )
                LEFT JOIN food_batches b ON b.id = d.batch_id
                GROUP BY r.id
                ORDER BY r.id ASC
                """
            ).fetchall()

            return [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "needs_halal": bool(row["needs_halal"]),
                    "has_cold_storage": bool(row["has_cold_storage"]),
                    "max_capacity_kg": float(row["max_capacity_kg"]),
                    "blocked_allergens": json.loads(row["blocked_allergens_json"]),
                    "current_assigned_kg": round(float(row["current_assigned_kg"]), 2),
                }
                for row in rows
            ]
