"""Backend failure and precision checks using a fresh SQLite file per test."""

import json
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "python-backend"
sys.path.insert(0, str(BACKEND_DIR))

import main
import seed
from database import BatchChangedError, DatabaseManager
from models import FoodBatchCreate, create_food_batch
from services import FoodManagementService, RuleEngineClient, RuleEngineUnavailableError


PAYLOAD = {
    "item_name": "Test chicken rice",
    "category": "cooked",
    "weight_kg": 2.5,
    "hours_to_expiry": 3.0,
    "storage_temp_c": 4.0,
    "halal": True,
    "allergens": [],
    "donor_name": "Test kitchen",
}
DECISION = {
    "action": "DONATE",
    "priority": "HIGH",
    "matched_recipient": "USM Student Food Bank",
    "reason": "Fixture decision",
}
COMPOST = DECISION | {"action": "COMPOST", "matched_recipient": "USM Campus Compost Centre"}


class MockRuleEngine(RuleEngineClient):
    def __init__(self, handler):
        super().__init__()
        self.transport = httpx.MockTransport(handler)

    def evaluate(self, batch, recipients, client=None, *, compost_facilities=None):
        with httpx.Client(transport=self.transport) as mock_client:
            return super().evaluate(
                batch,
                recipients=recipients,
                compost_facilities=compost_facilities,
                client=mock_client,
            )


class BackendRegressionTests(unittest.TestCase):
    def setUp(self):
        temp_dir = self.enterContext(TemporaryDirectory())
        self.db = DatabaseManager(Path(temp_dir) / "test.db")
        self.db.init_db()
        self.rules = MockRuleEngine(lambda request: httpx.Response(200, json=DECISION))
        self.service = FoodManagementService(db=self.db, rule_client=self.rules)

    def create_batch(self, **changes):
        return self.service.create_and_evaluate_batch(FoodBatchCreate(**(PAYLOAD | changes)))

    def snapshot(self):
        return [
            self.db.get_batch_by_id(row["id"], for_display=False)
            for row in self.db.get_all_batches_with_latest_decision()
        ]

    def reject_decisions(self, reason):
        with closing(sqlite3.connect(self.db.db_path)) as conn, conn:
            conn.execute(
                "CREATE TABLE rejected_decision_reasons (reason TEXT NOT NULL)"
            )
            conn.execute("INSERT INTO rejected_decision_reasons VALUES (?)", (reason,))
            conn.execute(
                """
                CREATE TRIGGER reject_test_decision BEFORE INSERT ON decisions
                WHEN NEW.reason IN (SELECT reason FROM rejected_decision_reasons)
                BEGIN SELECT RAISE(ABORT, 'test decision insert failed'); END
                """
            )

    def post_batch(self, handler):
        rules = MockRuleEngine(handler)
        service = FoodManagementService(db=self.db, rule_client=rules)
        with patch.multiple(main, db_manager=self.db, service=service, rule_client=rules):
            with TestClient(main.app) as api:
                return api.post("/api/batches", json=PAYLOAD)

    def test_malformed_json_returns_502_and_saves_nothing(self):
        response = self.post_batch(lambda request: httpx.Response(200, content=b"{"))
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error_code"], "PROLOG_INVALID_RESPONSE")
        self.assertIn("malformed JSON", response.json()["detail"])
        self.assertEqual(self.snapshot(), [])

    def test_missing_and_invalid_decision_fields_save_nothing(self):
        for body, field in (
            ({k: v for k, v in DECISION.items() if k != "reason"}, "reason"),
            (DECISION | {"action": "KEEP"}, "action"),
            (DECISION | {"priority": "URGENT"}, "priority"),
            (DECISION | {"matched_recipient": None}, "matched_recipient"),
        ):
            with self.subTest(field=field):
                response = self.post_batch(lambda request: httpx.Response(200, json=body))
                self.assertEqual(response.status_code, 502)
                self.assertEqual(response.json()["error_code"], "PROLOG_INVALID_RESPONSE")
                self.assertIn(field, response.json()["detail"])
                self.assertEqual(self.snapshot(), [])

    def test_connection_failure_and_timeout_preserve_503(self):
        for failure in (httpx.ConnectError, httpx.ReadTimeout):
            with self.subTest(failure=failure):
                def unavailable(request):
                    raise failure("Test upstream outage", request=request)

                response = self.post_batch(unavailable)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["error_code"], "PROLOG_UNAVAILABLE")
                self.assertEqual(self.snapshot(), [])

    def test_upstream_rejection_returns_502(self):
        response = self.post_batch(lambda request: httpx.Response(400))
        self.assertEqual(response.status_code, 502)
        self.assertIn("HTTP 400", response.json()["detail"])
        self.assertEqual(self.snapshot(), [])

    def test_failed_initial_decision_insert_rolls_back_batch(self):
        self.reject_decisions(DECISION["reason"])
        with self.assertRaisesRegex(sqlite3.IntegrityError, "test decision insert failed"):
            self.create_batch()
        self.assertEqual(self.snapshot(), [])

    def test_failed_re_evaluation_insert_preserves_batch_and_history(self):
        batch = self.create_batch()
        before = self.snapshot()
        self.reject_decisions(DECISION["reason"])
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.re_evaluate_batch(batch["id"])
        self.assertEqual(self.snapshot(), before)

    def test_mid_simulation_outage_rolls_back_and_retry_subtracts_once(self):
        self.create_batch()
        self.create_batch()
        before = self.snapshot()
        decisions = iter((httpx.Response(200, json=DECISION), httpx.Response(503)))
        self.service.rule_client = MockRuleEngine(lambda request: next(decisions))
        with self.assertRaises(RuleEngineUnavailableError):
            self.service.simulate_time_passing()
        self.assertEqual(self.snapshot(), before)

        self.service.rule_client = self.rules
        self.assertEqual(self.service.simulate_time_passing()["updated_count"], 2)
        for row in self.snapshot():
            self.assertEqual(row["hours_to_expiry"], 2.0)
            self.assertEqual(len(row["decision_history"]), 2)

    def test_database_error_on_second_simulated_decision_rolls_back_every_batch(self):
        self.create_batch()
        self.create_batch()
        before = self.snapshot()
        self.reject_decisions("Rejected after first simulated batch")
        decisions = iter((DECISION, DECISION | {"reason": "Rejected after first simulated batch"}))
        self.service.rule_client = MockRuleEngine(
            lambda request: httpx.Response(200, json=next(decisions))
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.simulate_time_passing()
        self.assertEqual(self.snapshot(), before)

    def test_simulation_rejects_a_batch_changed_during_evaluation(self):
        target = self.create_batch()
        second = self.create_batch()
        before = self.db.get_batch_by_id(second["id"], for_display=False)

        def change_status(request):
            self.db.update_batch_status(target["id"], "COLLECTED")
            return httpx.Response(200, json=DECISION)

        self.service.rule_client = MockRuleEngine(change_status)
        with self.assertRaises(BatchChangedError):
            self.service.simulate_time_passing()
        self.assertEqual(self.db.get_batch_by_id(second["id"], for_display=False), before)
        saved = self.db.get_batch_by_id(target["id"], for_display=False)
        self.assertEqual(saved["status"], "COLLECTED")
        self.assertEqual(saved["hours_to_expiry"], 3.0)
        self.assertEqual(len(saved["decision_history"]), 1)

    def test_failed_live_seed_preserves_original_data(self):
        self.create_batch()
        before = self.snapshot()
        decisions = iter((httpx.Response(200, json=DECISION), httpx.Response(503)))
        rules = MockRuleEngine(lambda request: next(decisions))
        with (
            patch.object(rules, "health", return_value={"status": "ok"}),
            patch.multiple(seed, DatabaseManager=lambda: self.db, RuleEngineClient=lambda: rules),
            self.assertRaises(RuleEngineUnavailableError),
        ):
            seed.seed_database()
        self.assertEqual(self.snapshot(), before)

    def test_failed_seed_insert_preserves_original_data_and_offline_seed_replaces_it(self):
        self.create_batch()
        before = self.snapshot()
        self.reject_decisions(seed.DEMO_BATCHES[1]["fallback"][3])
        with patch.object(seed, "DatabaseManager", return_value=self.db):
            with self.assertRaises(sqlite3.IntegrityError):
                seed.seed_database(offline=True)
            self.assertEqual(self.snapshot(), before)

            with closing(sqlite3.connect(self.db.db_path)) as conn, conn:
                conn.execute("DROP TRIGGER reject_test_decision")
            with patch.object(seed.RuleEngineClient, "evaluate") as evaluate:
                seed.seed_database(offline=True)
                evaluate.assert_not_called()

        self.assertEqual(len(self.snapshot()), 10)
        for row in self.snapshot():
            self.assertEqual(len(row["decision_history"]), 1)

    def test_values_near_thresholds_reach_prolog_without_rounding(self):
        received = []

        def capture(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json=COMPOST)

        self.service.rule_client = MockRuleEngine(capture)
        created = self.create_batch(weight_kg=15.001, hours_to_expiry=1.001, storage_temp_c=5.001)
        self.assertEqual(created["storage_temp_c"], 5.0)
        self.service.re_evaluate_batch(created["id"])
        self.service.simulate_time_passing(hours=1.0)

        for payload in received:
            self.assertEqual(payload["weight_kg"], 15.001)
            self.assertEqual(payload["storage_temp_c"], 5.001)
        self.assertEqual(received[0]["risk_score"], 92.0)
        self.assertEqual(received[0]["hours_to_expiry"], 1.001)
        self.assertEqual(received[1]["hours_to_expiry"], 1.001)
        self.assertAlmostEqual(received[2]["hours_to_expiry"], 0.001)
        self.assertAlmostEqual(self.snapshot()[0]["hours_to_expiry"], 0.001)

    def test_recipient_load_is_included_in_prolog_payload(self):
        self.create_batch()
        received = []

        def capture(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json=DECISION)

        self.service.rule_client = MockRuleEngine(capture)
        self.create_batch()

        usm = next(
            recipient
            for recipient in received[0]["recipients"]
            if recipient["name"] == "USM Student Food Bank"
        )
        self.assertEqual(usm["max_capacity_kg"], 15.0)
        self.assertEqual(usm["current_load_kg"], 2.5)
        self.assertEqual(received[0]["compost_facilities"][0]["current_load_kg"], 0.0)

    def test_re_evaluation_excludes_itself_but_keeps_other_pending_assignments(self):
        self.create_batch(weight_kg=1.001)
        batch = self.create_batch(weight_kg=13.999)
        received = []

        def capture(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json=COMPOST)

        self.service.rule_client = MockRuleEngine(capture)
        self.service.re_evaluate_batch(batch["id"])
        self.service.re_evaluate_batch(batch["id"])
        for payload in received:
            self.assertEqual(payload["recipients"][0]["current_load_kg"], 1.001)
            self.assertEqual(payload["compost_facilities"][0]["current_load_kg"], 0.0)
        self.assertEqual(self.db.get_compost_facilities_for_prolog()[0]["current_load_kg"], 13.999)
        self.service.update_status(batch["id"], "COLLECTED")
        self.assertEqual(self.db.get_compost_facilities_for_prolog()[0]["current_load_kg"], 0.0)

    def test_simulation_releases_expiring_batch_before_reassigning_capacity(self):
        self.create_batch(weight_kg=12.0, hours_to_expiry=1.0)
        self.create_batch(weight_kg=3.0, hours_to_expiry=2.0)
        received = []

        def evaluate(request):
            payload = json.loads(request.content)
            received.append(payload)
            return httpx.Response(200, json=COMPOST if payload["hours_to_expiry"] <= 0 else DECISION)

        self.service.rule_client = MockRuleEngine(evaluate)
        self.service.simulate_time_passing(hours=1.0)
        self.assertEqual([r["hours_to_expiry"] for r in received], [0.0, 1.0])
        self.assertEqual(received[1]["recipients"][0]["current_load_kg"], 0.0)
        self.assertEqual(received[1]["compost_facilities"][0]["current_load_kg"], 12.0)
        self.assertEqual(self.db.get_charity_recipients_for_prolog()[0]["current_load_kg"], 3.0)

    def test_live_seed_ignores_replaced_data_and_reserves_only_pending_batches(self):
        self.create_batch(weight_kg=15.0)
        loads = []
        demo = [
            {"payload": PAYLOAD | {"weight_kg": weight}, "status": status}
            for weight, status in [(4.5, "PENDING"), (8, "PENDING"), (1, "COLLECTED"), (2.5, "PENDING")]
        ]

        def capture(request):
            loads.append(json.loads(request.content)["recipients"][0]["current_load_kg"])
            return httpx.Response(200, json=DECISION)

        rules = MockRuleEngine(capture)
        with (
            patch.object(rules, "health", return_value={"status": "ok"}),
            patch.multiple(seed, DatabaseManager=lambda: self.db, RuleEngineClient=lambda: rules,
                           DEMO_BATCHES=demo),
        ):
            seed.seed_database()
        self.assertEqual(loads, [0.0, 4.5, 12.5, 12.5])

    def test_concurrent_assignment_cannot_overbook_a_recipient(self):
        def reserve_last_space(request):
            self.create_batch(weight_kg=14.0)
            return httpx.Response(200, json=DECISION)

        response = self.post_batch(reserve_last_space)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error_code"], "BATCH_CHANGED")
        self.assertEqual([batch["weight_kg"] for batch in self.snapshot()], [14.0])

    def test_collected_batch_cannot_reclaim_capacity_already_reassigned(self):
        first = self.create_batch(weight_kg=15.0)
        self.service.update_status(first["id"], "COLLECTED")
        self.create_batch()
        with self.assertRaises(BatchChangedError):
            self.service.update_status(first["id"], "PENDING")
        self.assertEqual(self.service.get_batch(first["id"])["status"], "COLLECTED")

    def test_flags_survive_re_evaluation_and_time_simulation(self):
        received = []

        def capture(request):
            received.append(json.loads(request.content))
            return httpx.Response(200, json=DECISION | {"action": "DISCARD", "matched_recipient": "None"})

        self.service.rule_client = MockRuleEngine(capture)
        batch = self.create_batch(sealed=True, contaminated=True, hours_to_expiry=-720)
        self.service.re_evaluate_batch(batch["id"])
        self.service.simulate_time_passing()
        self.assertEqual(len(received), 3)
        for payload in received:
            self.assertTrue(payload["sealed"])
            self.assertTrue(payload["contaminated"])
            self.assertEqual(payload["risk_score"], 100.0)
            self.assertEqual(payload["hours_to_expiry"], -720)

    def test_existing_database_keeps_history_and_deleted_facilities(self):
        batch = self.create_batch()
        site = next(r for r in self.service.list_recipients() if r["recipient_type"] == "COMPOST")
        self.service.delete_recipient(site["id"])
        # Reproduce the previous schema on this test's temporary database.
        with closing(sqlite3.connect(self.db.db_path)) as conn, conn:
            conn.execute("ALTER TABLE food_batches DROP COLUMN sealed")
            conn.execute("ALTER TABLE food_batches DROP COLUMN contaminated")
            conn.execute("ALTER TABLE decisions DROP COLUMN recipient_id")
        self.db.init_db()
        self.db.init_db()
        self.assertEqual(self.service.get_batch(batch["id"]), batch)
        self.assertEqual(self.db.get_charity_recipients_for_prolog()[0]["current_load_kg"], 2.5)
        self.assertEqual(self.db.get_compost_facilities_for_prolog(), [])

    def test_recipient_rename_preserves_pending_load_and_original_decision(self):
        batch = self.create_batch()
        recipient = self.service.list_recipients()[0]
        self.db.update_recipient(recipient["id"], {"name": "New pantry name"})
        self.assertEqual(self.service.get_recipient(recipient["id"])["current_assigned_kg"], 2.5)
        self.assertEqual(self.db.get_charity_recipients_for_prolog()[0]["current_load_kg"], 2.5)
        updated = self.service.get_batch(batch["id"])
        self.assertEqual(updated["matched_recipient"], "New pantry name")
        self.assertEqual(updated["decision_history"][0]["matched_recipient"], recipient["name"])

    def test_repeated_fractional_simulation_reaches_zero_at_expiry(self):
        self.create_batch(hours_to_expiry=0.4)
        for _ in range(4):
            self.service.simulate_time_passing(hours=0.1)
        self.assertEqual(self.snapshot()[0]["hours_to_expiry"], 0.0)
        self.assertEqual(self.snapshot()[0]["risk_score"], 100.0)

    def test_constructor_and_status_setter_agree(self):
        batch = create_food_batch(**PAYLOAD, status=" collected ")
        self.assertEqual(batch.status, "COLLECTED")
        with self.assertRaises(ValueError):
            create_food_batch(**PAYLOAD, status="unknown")
        with self.assertRaises(ValueError):
            batch.status = "unknown"
        self.assertEqual(batch.status, "COLLECTED")


if __name__ == "__main__":
    unittest.main()
