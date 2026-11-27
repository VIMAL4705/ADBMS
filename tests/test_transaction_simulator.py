"""MySQL integration checks for ACID, row locks, and real booking isolation.

Set RAILWAY_TEST_MYSQL=1 to run. Test bookings are uniquely tagged and removed
after each test; simulation tests only touch simulator-owned tables.
"""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import app


@unittest.skipUnless(
    os.getenv("RAILWAY_TEST_MYSQL") == "1",
    "set RAILWAY_TEST_MYSQL=1 to run against local MySQL",
)
class MySQLTransactionSimulatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.initialize_database()

    def setUp(self):
        self.journey_date = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        self.base_payload = {
            "train_no": "12635",
            "journey_date": self.journey_date,
            "class_code": "SL",
            "seat_code": "S1-01",
            "passenger_count": 1,
        }
        self.simulation_ids = []
        self.request_keys = []

    def tearDown(self):
        for simulation_id in self.simulation_ids:
            self._cleanup_simulation(simulation_id)
        self._cleanup_bookings(self.request_keys)

    def _cleanup_simulation(self, simulation_id):
        conn = app.connect_db()
        try:
            conn.start_transaction()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT transaction_id FROM lock_simulation_logs WHERE simulation_id = %s",
                (simulation_id,),
            )
            transaction_ids = {row[0] for row in cursor.fetchall()}
            transaction_ids.add(simulation_id)
            cursor.execute("DELETE FROM acid_simulation_records WHERE transaction_id = %s", (simulation_id,))
            cursor.execute("DELETE FROM acid_simulation_claims WHERE transaction_id = %s", (simulation_id,))
            cursor.execute("DELETE FROM lock_simulation_logs WHERE simulation_id = %s", (simulation_id,))
            cursor.execute("DELETE FROM acid_simulation_logs WHERE transaction_id = %s", (simulation_id,))
            marks = ",".join("%s" for _ in transaction_ids)
            cursor.execute(
                "DELETE FROM transaction_logs WHERE transaction_id IN (" + marks + ")",
                tuple(transaction_ids),
            )
            conn.commit()
            cursor.close()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _cleanup_bookings(self, request_keys):
        if not request_keys:
            return
        conn = app.connect_db()
        try:
            conn.start_transaction()
            cursor = conn.cursor()
            marks = ",".join("%s" for _ in request_keys)
            cursor.execute(
                "SELECT booking_id, passenger_id FROM bookings WHERE request_key IN (" + marks + ")",
                tuple(request_keys),
            )
            bookings = cursor.fetchall()
            booking_ids = [row[0] for row in bookings]
            passengers = {row[1] for row in bookings}
            if booking_ids:
                booking_marks = ",".join("%s" for _ in booking_ids)
                cursor.execute(
                    "SELECT passenger_id FROM booking_passengers WHERE booking_id IN (" + booking_marks + ")",
                    tuple(booking_ids),
                )
                passengers.update(row[0] for row in cursor.fetchall())
                cursor.execute(
                    "DELETE FROM cancellations WHERE booking_id IN (" + booking_marks + ")",
                    tuple(booking_ids),
                )
                cursor.execute(
                    "DELETE FROM bookings WHERE booking_id IN (" + booking_marks + ")",
                    tuple(booking_ids),
                )
            if passengers:
                passenger_marks = ",".join("%s" for _ in passengers)
                cursor.execute(
                    "DELETE FROM passengers WHERE passenger_id IN (" + passenger_marks + ")",
                    tuple(passengers),
                )
            conn.commit()
            cursor.close()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _booking_payload(self, train, class_item, seat_code, request_key, name):
        return {
            "passengers": [{
                "full_name": name,
                "phone": "",
                "gender": "PREFER_NOT_TO_SAY",
            }],
            "seat_codes": [seat_code],
            "train_no": train["train_no"],
            "journey_date": train["journey_date"],
            "from_code": train["from_code"],
            "to_code": train["to_code"],
            "class_code": class_item["code"],
            "request_key": request_key,
        }

    def _free_test_seats(self, minimum=1):
        services = app.search_trains("MS", "MDU", self.journey_date)
        train = next(service for service in services if service["train_no"] == "12635")
        class_item = next(item for item in train["classes"] if item["code"] == "SL")
        if len(class_item["seats"]) < minimum:
            self.skipTest("Not enough unbooked seats are available for this integration test.")
        return train, class_item, class_item["seats"][:minimum]

    def _execute_booking(self, payload):
        try:
            return app.create_booking(payload)
        except app.APIError as error:
            return error

    def test_simulator_http_endpoints_read_and_write_mysql(self):
        server = app.RailwayHTTPServer(("127.0.0.1", 0), app.RailwayHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(method, path, payload=None):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            content = response.read().decode("utf-8")
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError:
                parsed = content
            result = response.status, parsed
            connection.close()
            return result

        try:
            status, health = request("GET", "/api/health")
            self.assertEqual(status, 200)
            self.assertEqual(health["mysql_database"], "railway_booking")

            status, catalog = request("GET", "/api/simulations/catalog")
            self.assertEqual(status, 200)
            self.assertTrue(any(train["train_no"] == "12635" for train in catalog["trains"]))

            status, acid = request("POST", "/api/simulations/acid", {**self.base_payload, "property": "ATOMICITY"})
            self.assertEqual(status, 200, acid)
            self.assertEqual(acid["status"], "COMMITTED")
            self.simulation_ids.append(acid["transaction_id"])

            status, lock = request("POST", "/api/simulations/locks", {**self.base_payload, "mode": "SHARED"})
            self.assertEqual(status, 200, lock)
            self.assertEqual(lock["mode"], "SHARED (S)")
            self.simulation_ids.append(lock["simulation_id"])

            status, logs = request("GET", "/api/simulations/logs")
            self.assertEqual(status, 200)
            self.assertIn("summary", logs)
            self.assertIsInstance(logs["logs"], list)
            self.assertIn("avg_lock_acquire_ms", logs["summary"])
            self.assertIn("avg_lock_wait_ms", logs["summary"])

            status, page = request("GET", "/")
            self.assertEqual(status, 200)
            self.assertIn("acid-simulator", page)
            self.assertIn("lock-simulator", page)

            status, refreshed_logs = request("GET", "/api/simulations/logs")
            self.assertEqual(status, 200)
            acid_log = next(
                row for row in refreshed_logs["logs"]
                if row["transaction_id"] == acid["transaction_id"]
            )
            self.assertIn(str(acid["simulation_record_id"]), acid_log["result"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_atomicity_success_commits_only_simulation_records(self):
        conn = app.connect_db()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM bookings")
            bookings_before = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM passengers")
            passengers_before = cursor.fetchone()[0]
            cursor.close()
        finally:
            conn.close()

        result = app.TRANSACTION_SIMULATOR.simulate_acid({
            **self.base_payload, "property": "ATOMICITY",
        })
        self.simulation_ids.append(result["transaction_id"])
        self.assertEqual(result["status"], "COMMITTED")
        self.assertEqual(result["after"]["simulation_records"], 4)
        conn = app.connect_db()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM bookings")
            self.assertEqual(cursor.fetchone()[0], bookings_before)
            cursor.execute("SELECT COUNT(*) FROM passengers")
            self.assertEqual(cursor.fetchone()[0], passengers_before)
            cursor.close()
        finally:
            conn.close()

    def test_forced_failure_rolls_back_all_simulation_stages(self):
        result = app.TRANSACTION_SIMULATOR.simulate_acid({
            **self.base_payload, "property": "ATOMICITY", "simulate_failure": True,
        })
        self.simulation_ids.append(result["transaction_id"])
        self.assertEqual(result["status"], "ROLLED_BACK")
        self.assertEqual(result["after"]["simulation_records"], 0)
        self.assertFalse(result["database_confirmed"])

    def test_consistency_constraint_rejects_duplicate_simulated_seat(self):
        result = app.TRANSACTION_SIMULATOR.simulate_acid({
            **self.base_payload, "property": "CONSISTENCY",
        })
        self.simulation_ids.append(result["transaction_id"])
        self.assertEqual(result["status"], "PASSED")
        self.assertTrue(result["after"]["duplicate_claim_rejected"])
        self.assertEqual(result["after"]["simulation_claims_remaining"], 0)

    def test_two_users_racing_for_one_simulation_seat_have_one_winner(self):
        result = app.TRANSACTION_SIMULATOR.simulate_acid({
            **self.base_payload, "property": "ISOLATION",
        })
        self.simulation_ids.append(result["simulation_id"])
        self.assertEqual(result["winner_count"], 1)
        self.assertEqual(result["blocked_count"], 1)

    def test_durability_reads_committed_record_using_a_new_connection(self):
        result = app.TRANSACTION_SIMULATOR.simulate_acid({
            **self.base_payload, "property": "DURABILITY",
        })
        self.simulation_ids.append(result["transaction_id"])
        self.assertEqual(result["status"], "VERIFIED")
        self.assertIsNotNone(result["simulation_record_id"])
        conn = app.connect_db()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM acid_simulation_records WHERE transaction_id = %s",
                (result["transaction_id"],),
            )
            self.assertEqual(cursor.fetchone()[0], 4)
            cursor.execute(
                "SELECT COUNT(*) FROM acid_simulation_records WHERE transaction_id = %s AND record_id = %s",
                (result["transaction_id"], result["simulation_record_id"]),
            )
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.close()
        finally:
            conn.close()

    def test_shared_locks_coexist_on_the_same_seat(self):
        result = app.TRANSACTION_SIMULATOR.simulate_lock({**self.base_payload, "mode": "SHARED"})
        self.simulation_ids.append(result["simulation_id"])
        self.assertEqual([user["status"] for user in result["users"]], ["ACQUIRED", "ACQUIRED"])

    def test_exclusive_lock_makes_second_user_wait(self):
        result = app.TRANSACTION_SIMULATOR.simulate_lock({**self.base_payload, "mode": "EXCLUSIVE"})
        self.simulation_ids.append(result["simulation_id"])
        user_b = next(user for user in result["users"] if user["user"] == "User B")
        self.assertIn(user_b["status"], {"WAITED", "TIMEOUT"})
        self.assertGreaterEqual(user_b["wait_ms"], 250)
        self.assertIn("Simulator-only seat status: BOOKED by User A and committed", user_b["result"])
        conn = app.connect_db()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM acid_simulation_records WHERE transaction_id = %s AND stage = 'EXCLUSIVE_COMMITTED'",
                (result["simulation_id"],),
            )
            self.assertEqual(cursor.fetchone()[0], 1)
            cursor.close()
        finally:
            conn.close()

    def test_locking_one_seat_does_not_block_a_different_seat(self):
        result = app.TRANSACTION_SIMULATOR.simulate_lock({**self.base_payload, "mode": "ROW_LEVEL"})
        self.simulation_ids.append(result["simulation_id"])
        self.assertNotEqual(result["record_ref"], result["other_seat_code"])
        self.assertTrue(all(user["status"] == "ACQUIRED" for user in result["users"]))

    def test_deadlock_is_detected_and_one_transaction_is_rolled_back(self):
        result = app.TRANSACTION_SIMULATOR.simulate_lock({**self.base_payload, "mode": "DEADLOCK"})
        self.simulation_ids.append(result["simulation_id"])
        self.assertTrue(result["deadlock_detected"], result["users"])
        self.assertIsNotNone(result["victim"])
        self.assertEqual(sum(user["status"] == "COMMITTED" for user in result["users"]), 1)

    def test_real_booking_race_for_same_seat_commits_only_one_booking(self):
        train, class_item, seats = self._free_test_seats(1)
        seat_code = seats[0]
        request_keys = ["same-seat-" + uuid.uuid4().hex, "same-seat-" + uuid.uuid4().hex]
        self.request_keys.extend(request_keys)
        start = threading.Barrier(2)
        payloads = [
            self._booking_payload(
                train, class_item, seat_code, request_keys[i],
                "Same Seat Test " + uuid.uuid4().hex[:8],
            )
            for i in range(2)
        ]

        def contender(payload):
            start.wait(timeout=5)
            return self._execute_booking(payload)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(contender, payloads))
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
        errors = [result for result in results if isinstance(result, app.APIError)]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].status, 409)

    def test_real_bookings_for_different_seats_can_both_commit(self):
        train, class_item, seats = self._free_test_seats(2)
        request_keys = ["different-seat-" + uuid.uuid4().hex for _ in range(2)]
        self.request_keys.extend(request_keys)
        payloads = [
            self._booking_payload(
                train, class_item, seats[i], request_keys[i],
                "Different Seat Test " + uuid.uuid4().hex[:8],
            )
            for i in range(2)
        ]
        start = threading.Barrier(2)

        def contender(payload):
            start.wait(timeout=5)
            return self._execute_booking(payload)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(contender, payloads))
        errors = [result for result in results if isinstance(result, app.APIError)]
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertNotEqual(results[0]["pnr"], results[1]["pnr"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
