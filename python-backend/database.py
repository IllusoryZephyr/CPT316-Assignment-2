"""SQLite Persistence Layer for the Food Redistribution & Expiry Rule Engine."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from models import DecisionRecord, FoodBatch


DEFAULT_DB_PATH = Path(__file__).resolve().parent / "food_redistribution.db"

DEFAULT_RECIPIENTS = [
    ("USM Student Food Bank", True, True, 15.0, ["peanuts", "tree_nuts"]),
    ("Penang Soup Kitchen", True, True, 20.0, ["shellfish"]),
    ("Komtar Community Shelter", False, True, 25.0, ["shellfish", "pork"]),
    ("Sunshine Elderly Home", True, True, 12.0, ["peanuts", "dairy"]),
    ("Desasiswa Dry Pantry", True, False, 30.0, []),
    ("USM Campus Compost Centre", False, False, 100.0, []),
]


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
        with self._connect() as conn:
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
        with self._connect() as conn:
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
        """Remove all food_batches and decisions (used by seed.py before demo)."""
        with self._connect() as conn:
            conn.execute("DELETE FROM decisions;")
            conn.execute("DELETE FROM food_batches;")
            conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('food_batches', 'decisions');")

    def insert_batch(self, batch: FoodBatch) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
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
            batch_id = int(cur.lastrowid)
            batch.batch_id = batch_id
            return batch_id

    def insert_decision(self, decision: DecisionRecord) -> int:
        d = decision.to_dict()
        with self._connect() as conn:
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

    @staticmethod
    def _row_to_batch_dict(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "item_name": row["item_name"],
            "category": row["category"],
            "weight_kg": round(float(row["weight_kg"]), 2),
            "hours_to_expiry": round(float(row["hours_to_expiry"]), 2),
            "storage_temp_c": round(float(row["storage_temp_c"]), 2),
            "halal": bool(row["halal"]),
            "allergens": json.loads(row["allergens_json"]),
            "donor_name": row["donor_name"],
            "risk_score": round(float(row["risk_score"]), 2),
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "action": row["action"],
            "priority": row["priority"],
            "matched_recipient": row["matched_recipient"],
            "reason": row["reason"],
            "evaluated_at": row["evaluated_at"],
        }

    def get_all_batches_with_latest_decision(self, status: Optional[str] = None) -> list[dict]:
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

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_batch_dict(r) for r in rows]

    def get_batch_by_id(self, batch_id: int) -> Optional[dict]:
        with self._connect() as conn:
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
            result = self._row_to_batch_dict(row)
            history_rows = conn.execute(
                "SELECT * FROM decisions WHERE batch_id = ? ORDER BY id DESC",
                (batch_id,),
            ).fetchall()
            result["decision_history"] = [dict(h) for h in history_rows]
            return result

    def get_expiring_batches(self, within_hours: float = 4.0) -> list[dict]:
        with self._connect() as conn:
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
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE food_batches SET status = ?, updated_at = ? WHERE id = ?",
                (status.strip().upper(), now, batch_id),
            )
            return cur.rowcount > 0

    def update_batch_expiry_and_risk(
        self, batch_id: int, hours_to_expiry: float, risk_score: float
    ) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE food_batches
                SET hours_to_expiry = ?, risk_score = ?, updated_at = ?
                WHERE id = ?
                """,
                (round(hours_to_expiry, 2), round(risk_score, 2), now, batch_id),
            )
            return cur.rowcount > 0

    def get_waste_summary(self) -> dict:
        actions = ("DONATE", "DISCOUNT", "COMPOST", "DISCARD")
        by_action = {a: {"action": a, "weight_kg": 0.0, "count": 0} for a in actions}

        with self._connect() as conn:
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
            kg = round(float(row["total_kg"]), 2)
            cnt = int(row["batch_count"])
            if act in by_action:
                by_action[act]["weight_kg"] = kg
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
        with self._connect() as conn:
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
