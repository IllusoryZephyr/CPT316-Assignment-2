"""End-to-End Integration Test Suite for Food Redistribution & Expiry Rule Engine.

Covers all 8 required QA test cases across FastAPI (port 8000) and SWI-Prolog (port 8080),
plus status update and summary aggregation verification.

Usage:
    python tests/test_e2e.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

BASE_URL = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8000")
PROLOG_URL = os.environ.get("E2E_PROLOG_URL", "http://127.0.0.1:8080")

# Allow importing backend modules for Test Case 8 (graceful offline Prolog verification)
ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "python-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def run_tests() -> int:
    results: list[tuple[str, str, str, str]] = []

    with httpx.Client(base_url=BASE_URL, timeout=10.0) as client:
        # Pre-check health
        health = client.get("/health")
        assert health.status_code == 200, f"Backend unhealthy: {health.text}"
        health_json = health.json()
        assert health_json["prolog_status"] == "ok", (
            f"SWI-Prolog must be running on {PROLOG_URL}: {health_json}"
        )

        # TC-1: Halal cooked food, safe temp, short expiry -> DONATE to USM Student Food Bank
        tc1_payload = {
            "item_name": "Halal Chicken Rice",
            "category": "cooked",
            "weight_kg": 4.0,
            "hours_to_expiry": 3.0,
            "storage_temp_c": 4.0,
            "halal": True,
            "allergens": ["egg"],
            "donor_name": "Desasiswa Cafe A",
        }
        r1 = client.post("/api/batches", json=tc1_payload)
        assert r1.status_code == 201, r1.text
        d1 = r1.json()
        assert d1["action"] == "DONATE", d1
        assert d1["priority"] == "HIGH", d1
        assert d1["matched_recipient"] == "USM Student Food Bank", d1
        results.append(("TC-1", "Halal cooked, safe temp, urgent", "DONATE (USM Student Food Bank)", f"{d1['action']} ({d1['matched_recipient']}) -> PASS"))

        # TC-2: Cooked food with peanuts -> skips USM Student Food Bank, backtracks to Penang Soup Kitchen
        tc2_payload = {
            "item_name": "Nasi Lemak",
            "category": "cooked",
            "weight_kg": 4.5,
            "hours_to_expiry": 3.0,
            "storage_temp_c": 5.0,
            "halal": True,
            "allergens": ["peanuts", "egg"],
            "donor_name": "Desasiswa Cafe A",
        }
        r2 = client.post("/api/batches", json=tc2_payload)
        assert r2.status_code == 201, r2.text
        d2 = r2.json()
        assert d2["action"] == "DONATE", d2
        assert d2["matched_recipient"] == "Penang Soup Kitchen", d2
        results.append(("TC-2", "Cooked with peanuts (backtracking)", "DONATE (Penang Soup Kitchen)", f"{d2['action']} ({d2['matched_recipient']}) -> PASS"))

        # TC-3: Cooked food left at 25C -> COMPOST (unsafe temperature danger zone)
        tc3_payload = {
            "item_name": "Room-Temp Bihun Goreng",
            "category": "cooked",
            "weight_kg": 3.5,
            "hours_to_expiry": 4.0,
            "storage_temp_c": 25.0,
            "halal": True,
            "allergens": [],
            "donor_name": "Cafe B",
        }
        r3 = client.post("/api/batches", json=tc3_payload)
        assert r3.status_code == 201, r3.text
        d3 = r3.json()
        assert d3["action"] == "COMPOST", d3
        assert d3["priority"] == "HIGH", d3
        assert d3["matched_recipient"] == "USM Campus Compost Centre", d3
        results.append(("TC-3", "Cooked at 25C (danger zone)", "COMPOST (HIGH)", f"{d3['action']} ({d3['priority']}) -> PASS"))

        # TC-4: Expired sealed packaged food -> DISCARD
        tc4_payload = {
            "item_name": "Expired Canned Tuna",
            "category": "packaged",
            "weight_kg": 2.0,
            "hours_to_expiry": -2.0,
            "storage_temp_c": 24.0,
            "halal": True,
            "allergens": ["fish"],
            "donor_name": "Mini Market",
        }
        r4 = client.post("/api/batches", json=tc4_payload)
        assert r4.status_code == 201, r4.text
        d4 = r4.json()
        assert d4["action"] == "DISCARD", d4
        assert d4["priority"] == "HIGH", d4
        assert d4["matched_recipient"] == "None", d4
        results.append(("TC-4", "Expired packaged food", "DISCARD (None)", f"{d4['action']} ({d4['matched_recipient']}) -> PASS"))

        # TC-5: Safe food exceeding all charities' capacity (50kg) -> DISCOUNT
        tc5_payload = {
            "item_name": "Bulk Banquet Fried Rice",
            "category": "cooked",
            "weight_kg": 50.0,
            "hours_to_expiry": 3.0,
            "storage_temp_c": 4.0,
            "halal": True,
            "allergens": [],
            "donor_name": "USM Banquet Hall",
        }
        r5 = client.post("/api/batches", json=tc5_payload)
        assert r5.status_code == 201, r5.text
        d5 = r5.json()
        assert d5["action"] == "DISCOUNT", d5
        assert d5["priority"] == "MEDIUM", d5
        assert d5["matched_recipient"] == "Campus Discount Corner", d5
        results.append(("TC-5", "Safe food exceeding capacity (50kg)", "DISCOUNT (MEDIUM)", f"{d5['action']} ({d5['priority']}) -> PASS"))

        # TC-6: Simulate time passing -> batch with 1.0h transitions from DONATE to COMPOST
        tc6_seed = client.post(
            "/api/batches",
            json={
                "item_name": "Time-Test Mee Goreng",
                "category": "cooked",
                "weight_kg": 2.5,
                "hours_to_expiry": 1.0,
                "storage_temp_c": 4.0,
                "halal": True,
                "allergens": [],
                "donor_name": "Desasiswa Cafe C",
            },
        )
        assert tc6_seed.status_code == 201, tc6_seed.text
        tc6_batch = tc6_seed.json()
        assert tc6_batch["action"] == "DONATE", tc6_batch

        sim_resp = client.post("/api/simulate-time", json={"hours": 1.0})
        assert sim_resp.status_code == 200, sim_resp.text
        sim_data = sim_resp.json()
        transitions = {t["batch_id"]: t for t in sim_data["transitions"]}
        assert tc6_batch["id"] in transitions, f"Expected transition for #{tc6_batch['id']}: {sim_data}"
        assert transitions[tc6_batch["id"]]["to_action"] == "COMPOST", transitions

        exp_resp = client.get("/api/batches/expiring?hours=4")
        assert exp_resp.status_code == 200, exp_resp.text
        exp_ids = {b["id"] for b in exp_resp.json()["batches"]}
        assert tc6_batch["id"] in exp_ids, "Expired batch should appear in /api/batches/expiring"
        results.append(("TC-6", "Simulate +1h time passing trigger", "DONATE -> COMPOST + Alert", f"Transitioned #{tc6_batch['id']} to COMPOST -> PASS"))

        # TC-7: Invalid input (negative weight) -> blocked with HTTP 422
        tc7_payload = {
            "item_name": "Invalid Batch",
            "category": "cooked",
            "weight_kg": -3.0,
            "hours_to_expiry": 2.0,
            "storage_temp_c": 4.0,
            "halal": True,
            "allergens": [],
            "donor_name": "Cafe A",
        }
        r7 = client.post("/api/batches", json=tc7_payload)
        assert r7.status_code == 422, f"Expected 422, got {r7.status_code}: {r7.text}"
        results.append(("TC-7", "Invalid input (negative weight)", "HTTP 422 Validation Error", f"HTTP {r7.status_code} -> PASS"))

        # Extra check: PATCH status & GET summary
        patch_resp = client.patch(f"/api/batches/{d1['id']}/status", json={"status": "COLLECTED"})
        assert patch_resp.status_code == 200, patch_resp.text
        assert patch_resp.json()["status"] == "COLLECTED"

        summary_resp = client.get("/api/summary")
        assert summary_resp.status_code == 200, summary_resp.text
        summary = summary_resp.json()
        for act in ("DONATE", "DISCOUNT", "COMPOST", "DISCARD"):
            assert act in summary["by_action"], summary

        # TC-9: Dynamic Recipient CRUD (Add -> Match -> Edit -> Skip -> Delete)
        rec_create = client.post(
            "/api/recipients",
            json={
                "name": "Penang Bulk Relief",
                "needs_halal": True,
                "has_cold_storage": True,
                "max_capacity_kg": 60.0,
                "blocked_allergens": [],
                "recipient_type": "CHARITY",
            },
        )
        assert rec_create.status_code == 201, rec_create.text
        rec_id = rec_create.json()["id"]

        try:
            # 50kg safe cooked food now matches Penang Bulk Relief instead of DISCOUNT
            tc9_match = client.post("/api/batches", json=tc5_payload)
            assert tc9_match.status_code == 201, tc9_match.text
            d9_match = tc9_match.json()
            assert d9_match["action"] == "DONATE", d9_match
            assert d9_match["matched_recipient"] == "Penang Bulk Relief", d9_match

            # Update Penang Bulk Relief to block peanuts
            rec_patch = client.patch(
                f"/api/recipients/{rec_id}",
                json={"blocked_allergens": ["peanuts"]},
            )
            assert rec_patch.status_code == 200, rec_patch.text
            assert rec_patch.json()["blocked_allergens"] == ["peanuts"]

            # 50kg cooked food WITH peanuts now skips Penang Bulk Relief -> DISCOUNT
            tc9_skip_payload = dict(tc5_payload, allergens=["peanuts"])
            tc9_skip = client.post("/api/batches", json=tc9_skip_payload)
            assert tc9_skip.status_code == 201, tc9_skip.text
            d9_skip = tc9_skip.json()
            assert d9_skip["action"] == "DISCOUNT", d9_skip
        finally:
            rec_del = client.delete(f"/api/recipients/{rec_id}")
            assert rec_del.status_code == 200, rec_del.text
            rec_gone = client.get(f"/api/recipients/{rec_id}")
            assert rec_gone.status_code == 404, rec_gone.text

        results.append(("TC-9", "Dynamic recipient CRUD + Prolog", "DONATE -> Edit -> DISCOUNT -> Delete", "All 4 CRUD stages -> PASS"))

    # TC-8: Prolog server unavailable -> graceful 503 PROLOG_UNAVAILABLE error
    from fastapi.testclient import TestClient
    import main as backend_main
    from services import FoodManagementService, RuleEngineClient

    original_service = backend_main.service
    try:
        backend_main.service = FoodManagementService(
            db=backend_main.db_manager,
            rule_client=RuleEngineClient(base_url="http://127.0.0.1:18089", timeout=0.5),
        )
        tc = TestClient(backend_main.app)
        r8 = tc.post("/api/batches", json=tc1_payload)
        assert r8.status_code == 503, f"Expected 503, got {r8.status_code}: {r8.text}"
        err_body = r8.json()
        assert err_body["error_code"] == "PROLOG_UNAVAILABLE", err_body
        results.append(("TC-8", "Prolog server unreachable", "HTTP 503 PROLOG_UNAVAILABLE", f"HTTP {r8.status_code} ({err_body['error_code']}) -> PASS"))
    finally:
        backend_main.service = original_service

    # Print formatted Test Results table
    print(f"\n=== END-TO-END TEST RESULTS ({len(results)}/{len(results)} PASSED) ===")
    print(f"{'ID':<6} | {'Scenario':<36} | {'Expected':<28} | {'Actual Result'}")
    print("-" * 105)
    for tc_id, scenario, expected, actual in results:
        print(f"{tc_id:<6} | {scenario:<36} | {expected:<28} | {actual}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_tests())
