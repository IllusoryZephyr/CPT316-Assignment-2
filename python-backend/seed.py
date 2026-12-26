"""Database Seeder for Realistic Demo Data.

Populates 10 realistic Penang / USM campus surplus food batches covering all
four rule-engine outcomes (DONATE, DISCOUNT, COMPOST, DISCARD) and all four
food categories (cooked, dairy, produce, packaged).

Usage:
    python python-backend/seed.py
    python python-backend/seed.py --offline
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_CURRENT_DIR = Path(__file__).resolve().parent
if str(_CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(_CURRENT_DIR))

from database import DatabaseManager
from models import DecisionRecord, FoodBatchCreate, create_food_batch
from services import RuleEngineClient, RuleEngineUnavailableError


DEMO_BATCHES = [
    {
        "payload": {
            "item_name": "Nasi Lemak",
            "category": "cooked",
            "weight_kg": 4.5,
            "hours_to_expiry": 3.0,
            "storage_temp_c": 5.0,
            "halal": True,
            "allergens": ["peanuts", "egg"],
            "donor_name": "Desasiswa Cafe A",
        },
        "status": "PENDING",
        "fallback": (
            "DONATE",
            "HIGH",
            "Penang Soup Kitchen",
            "Safe cooked food within 6.0h window (3.0h left); matches halal, cold-storage, capacity, and allergen requirements for Penang Soup Kitchen.",
        ),
    },
    {
        "payload": {
            "item_name": "Chicken Briyani",
            "category": "cooked",
            "weight_kg": 8.0,
            "hours_to_expiry": 1.0,
            "storage_temp_c": 4.0,
            "halal": True,
            "allergens": [],
            "donor_name": "Aman Damai Cafeteria",
        },
        "status": "PENDING",
        "fallback": (
            "DONATE",
            "HIGH",
            "USM Student Food Bank",
            "Safe cooked food within 6.0h window (1.0h left); matches halal, cold-storage, capacity, and allergen requirements for USM Student Food Bank.",
        ),
    },
    {
        "payload": {
            "item_name": "Char Kuey Teow (Non-Halal)",
            "category": "cooked",
            "weight_kg": 6.0,
            "hours_to_expiry": 2.5,
            "storage_temp_c": 65.0,
            "halal": False,
            "allergens": ["egg"],
            "donor_name": "Sungai Dua Hawker Stall",
        },
        "status": "COLLECTED",
        "fallback": (
            "DONATE",
            "HIGH",
            "Komtar Community Shelter",
            "Safe cooked food within 6.0h window (2.5h left); matches halal, cold-storage, capacity, and allergen requirements for Komtar Community Shelter.",
        ),
    },
    {
        "payload": {
            "item_name": "Fresh Farm Milk",
            "category": "dairy",
            "weight_kg": 5.0,
            "hours_to_expiry": 8.0,
            "storage_temp_c": 3.5,
            "halal": True,
            "allergens": ["dairy"],
            "donor_name": "USM Co-op Mart",
        },
        "status": "PENDING",
        "fallback": (
            "DONATE",
            "HIGH",
            "USM Student Food Bank",
            "Safe dairy food within 12.0h window (8.0h left); matches halal, cold-storage, capacity, and allergen requirements for USM Student Food Bank.",
        ),
    },
    {
        "payload": {
            "item_name": "Cavendish Bananas",
            "category": "produce",
            "weight_kg": 18.0,
            "hours_to_expiry": 16.0,
            "storage_temp_c": 12.0,
            "halal": True,
            "allergens": [],
            "donor_name": "Bayan Baru Grocer",
        },
        "status": "COLLECTED",
        "fallback": (
            "DONATE",
            "HIGH",
            "Penang Soup Kitchen",
            "Safe produce food within 24.0h window (16.0h left); matches halal, cold-storage, capacity, and allergen requirements for Penang Soup Kitchen.",
        ),
    },
    {
        "payload": {
            "item_name": "Wholemeal Sandwich Loaves",
            "category": "packaged",
            "weight_kg": 7.5,
            "hours_to_expiry": 96.0,
            "storage_temp_c": 22.0,
            "halal": True,
            "allergens": ["gluten"],
            "donor_name": "Campus Bakery",
        },
        "status": "PENDING",
        "fallback": (
            "DISCOUNT",
            "LOW",
            "Campus Discount Corner",
            "Safe packaged food with ample shelf life (96.0h remaining); offered at Campus Discount Corner.",
        ),
    },
    {
        "payload": {
            "item_name": "Catering Fried Rice Bulk",
            "category": "cooked",
            "weight_kg": 35.0,
            "hours_to_expiry": 4.0,
            "storage_temp_c": 4.5,
            "halal": True,
            "allergens": ["egg"],
            "donor_name": "Dewan Tuanku Syed Putra Catering",
        },
        "status": "PENDING",
        "fallback": (
            "DISCOUNT",
            "MEDIUM",
            "Campus Discount Corner",
            "Safe cooked food (35.0 kg, 4.0h left), but no charity matched all halal/cold-storage/capacity/allergen constraints; marked down for quick sale.",
        ),
    },
    {
        "payload": {
            "item_name": "Warm Curry Laksa",
            "category": "cooked",
            "weight_kg": 4.0,
            "hours_to_expiry": 3.0,
            "storage_temp_c": 26.0,
            "halal": True,
            "allergens": ["shellfish"],
            "donor_name": "Desasiswa Cafe B",
        },
        "status": "PENDING",
        "fallback": (
            "COMPOST",
            "HIGH",
            "USM Campus Compost Centre",
            "Cooked food stored at 26.0 C is in the temperature danger zone (5.0-60.0 C). Organic item routed to USM Campus Compost Centre.",
        ),
    },
    {
        "payload": {
            "item_name": "Overripe Papaya Crate",
            "category": "produce",
            "weight_kg": 10.0,
            "hours_to_expiry": -1.5,
            "storage_temp_c": 14.0,
            "halal": True,
            "allergens": [],
            "donor_name": "Gelugor Fruit Stall",
        },
        "status": "COMPLETED",
        "fallback": (
            "COMPOST",
            "HIGH",
            "USM Campus Compost Centre",
            "Expired produce batch (hours_to_expiry: -1.5 <= 0); unsafe for human consumption. Organic item routed to USM Campus Compost Centre.",
        ),
    },
    {
        "payload": {
            "item_name": "Expired Canned Sardines",
            "category": "packaged",
            "weight_kg": 5.5,
            "hours_to_expiry": -12.0,
            "storage_temp_c": 24.0,
            "halal": True,
            "allergens": ["fish"],
            "donor_name": "Mini Market Tekun",
        },
        "status": "COMPLETED",
        "fallback": (
            "DISCARD",
            "HIGH",
            "None",
            "Expired packaged batch (hours_to_expiry: -12.0 <= 0); unsafe for human consumption. Non-compostable item must be safely discarded.",
        ),
    },
]


def seed_database(offline: bool = False) -> None:
    db = DatabaseManager()
    db.init_db()
    db.clear_all_data()
    db.seed_recipients()

    client = RuleEngineClient()
    prolog_online = False
    if not offline:
        try:
            client.health()
            prolog_online = True
        except RuleEngineUnavailableError:
            print(
                "[WARNING] SWI-Prolog server (http://localhost:8080) is offline. "
                "Using deterministic fallback decisions for seeding."
            )

    for entry in DEMO_BATCHES:
        validated = FoodBatchCreate(**entry["payload"])
        batch = create_food_batch(
            item_name=validated.item_name,
            category=validated.category,
            weight_kg=validated.weight_kg,
            hours_to_expiry=validated.hours_to_expiry,
            storage_temp_c=validated.storage_temp_c,
            halal=validated.halal,
            allergens=validated.allergens,
            donor_name=validated.donor_name,
            status=entry["status"],
        )

        if prolog_online:
            decision_data = client.evaluate(batch)
        else:
            act, prio, recip, reason = entry["fallback"]
            decision_data = {
                "action": act,
                "priority": prio,
                "matched_recipient": recip,
                "reason": reason,
            }

        batch_id = db.insert_batch(batch)
        db.insert_decision(
            DecisionRecord(
                batch_id=batch_id,
                action=decision_data["action"],
                priority=decision_data["priority"],
                matched_recipient=decision_data["matched_recipient"],
                reason=decision_data["reason"],
            )
        )
        print(
            f"Seeded #{batch_id:02d} | {batch.item_name:<28} | "
            f"{decision_data['action']:<8} | {decision_data['matched_recipient']}"
        )

    print(f"\nDone! Seeded {len(DEMO_BATCHES)} batches into {db.db_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed realistic demo food batches.")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip live SWI-Prolog calls and use fallback decisions.",
    )
    args = parser.parse_args()
    seed_database(offline=args.offline)
