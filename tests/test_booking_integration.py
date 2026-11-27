"""Direct MySQL booking checks. Set RAILWAY_TEST_MYSQL=1 to run database tests."""

from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import threading
import unittest
import uuid
from unittest.mock import patch

import app


class BookingValidationTests(unittest.TestCase):
    def test_rejects_duplicate_seats_for_two_passengers(self):
        payload = {
            "passengers": [
                {"full_name": "Passenger One", "gender": "FEMALE"},
                {"full_name": "Passenger Two", "gender": "MALE"},
            ],
            "seat_codes": ["S1-01", "S1-01"],
            "train_no": "12635",
            "journey_date": (dt.date.today() + dt.timedelta(days=1)).isoformat(),
            "from_code": "MS",
            "to_code": "MDU",
            "class_code": "SL",
        }
        with self.assertRaisesRegex(app.APIError, "different seat"):
            app.normalize_booking_payload(payload)


@unittest.skipUnless(os.getenv("RAILWAY_TEST_MYSQL") == "1", "set RAILWAY_TEST_MYSQL=1 to run against local MySQL")
class MySQLBookingFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.initialize_database()

    def _run_and_free_seat(self):
        journey = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        conn = app.connect_db()
        try:
            row = app.db_execute(
                conn,
                "SELECT run_id FROM train_runs WHERE train_no = ? AND journey_date = ?",
                ("12635", journey),
            ).fetchone()
            run_id = row["run_id"] if row else None
        finally:
            conn.close()

        run_was_existing = run_id is not None
        train = next(item for item in app.search_trains("MS", "MDU", journey) if item["train_no"] == "12635")
        if run_id is None:
            conn = app.connect_db()
            try:
                row = app.db_execute(
                    conn,
                    "SELECT run_id FROM train_runs WHERE train_no = ? AND journey_date = ?",
                    ("12635", journey),
                ).fetchone()
                run_id = row["run_id"] if row else None
            finally:
                conn.close()
        for category in train["classes"]:
            if category["seats"]:
                return train, category, category["seats"][0], run_id, run_was_existing
        self.skipTest("No free seat exists on the selected future train run.")

    def _payload(self, train, category, seat_code, request_key, name):
        return {
            "passengers": [{"full_name": name, "phone": "", "gender": "PREFER_NOT_TO_SAY"}],
            "seat_codes": [seat_code],
            "train_no": train["train_no"],
            "journey_date": train["journey_date"],
            "from_code": train["from_code"],
            "to_code": train["to_code"],
            "class_code": category["code"],
            "request_key": request_key,
        }

    def _start_http_server(self):
        server = app.RailwayHTTPServer(("127.0.0.1", 0), app.RailwayHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread

    def _request(self, server, method, path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        connection.request(method, path, body=body, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        result = response.status, response.read()
        connection.close()
        return result

    def _cleanup(self, request_key, run_id, run_was_existing):
        conn = app.connect_db()
        try:
            conn.start_transaction()
            cursor = conn.cursor()
            cursor.execute("SELECT booking_id, passenger_id FROM bookings WHERE request_key = %s", (request_key,))
            booking_rows = cursor.fetchall()
            booking_ids = [row[0] for row in booking_rows]
            passenger_ids = {row[1] for row in booking_rows}
            if booking_ids:
                marks = ",".join("%s" for _ in booking_ids)
                cursor.execute(
                    f"SELECT passenger_id FROM booking_passengers WHERE booking_id IN ({marks})",
                    tuple(booking_ids),
                )
                passenger_ids.update(row[0] for row in cursor.fetchall())
                cursor.execute(f"DELETE FROM cancellations WHERE booking_id IN ({marks})", tuple(booking_ids))
                # The new direct-booking path never creates payment rows; leave all
                # historical payment records untouched.
                cursor.execute(f"DELETE FROM bookings WHERE booking_id IN ({marks})", tuple(booking_ids))
            if passenger_ids:
                passenger_marks = ",".join("%s" for _ in passenger_ids)
                cursor.execute(f"DELETE FROM passengers WHERE passenger_id IN ({passenger_marks})", tuple(passenger_ids))
            if run_id is not None and not run_was_existing:
                cursor.execute(
                    "DELETE FROM train_runs WHERE run_id = %s "
                    "AND NOT EXISTS (SELECT 1 FROM bookings WHERE bookings.run_id = train_runs.run_id)",
                    (run_id,),
                )
            conn.commit()
            cursor.close()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def test_booking_api_saves_ticket_and_blocks_duplicate_seat(self):
        train, category, seat_code, run_id, run_was_existing = self._run_and_free_seat()
        request_key = "test-booking-" + uuid.uuid4().hex
        name = "Booking Test " + uuid.uuid4().hex[:10]
        payload = self._payload(train, category, seat_code, request_key, name)
        server, thread = self._start_http_server()
        try:
            status, body = self._request(server, "POST", "/api/book", payload)
            self.assertEqual(status, 200, body.decode("utf-8"))
            ticket = json.loads(body)
            self.assertEqual(ticket["status"], "CONFIRMED")
            self.assertTrue(ticket["pnr"].startswith("TN"))
            self.assertEqual(ticket["passengers"][0]["full_name"], name)
            self.assertEqual(ticket["passengers"][0]["seat_code"], seat_code)

            conn = app.connect_db()
            try:
                cursor = conn.cursor(dictionary=True)
                cursor.execute(
                    """SELECT b.booking_id, b.pnr, b.status, b.coach_class, b.fare,
                              p.full_name, r.train_no, r.journey_date, s.seat_code
                       FROM bookings b
                       JOIN passengers p ON p.passenger_id = b.passenger_id
                       JOIN train_runs r ON r.run_id = b.run_id
                       JOIN seats s ON s.seat_id = b.seat_id
                       WHERE b.request_key = %s""",
                    (request_key,),
                )
                stored = cursor.fetchone()
                self.assertIsNotNone(stored)
                self.assertEqual(stored["status"], "CONFIRMED")
                self.assertEqual(stored["full_name"], name)
                self.assertEqual(stored["seat_code"], seat_code)
                cursor.execute("SELECT COUNT(*) AS total FROM passenger_booking_details WHERE booking_id = %s", (stored["booking_id"],))
                self.assertEqual(cursor.fetchone()["total"], 1)
                cursor.execute("SELECT COUNT(*) AS total FROM payments WHERE booking_id = %s", (stored["booking_id"],))
                self.assertEqual(cursor.fetchone()["total"], 0)
                cursor.close()
            finally:
                conn.close()

            # Repeated submit with the same idempotency key returns the ticket,
            # without adding another booking or passenger.
            repeated_status, repeated_body = self._request(server, "POST", "/api/book", payload)
            self.assertEqual(repeated_status, 200)
            self.assertEqual(json.loads(repeated_body)["pnr"], ticket["pnr"])

            # The ticket lookup endpoint returns the saved ticket for display.
            lookup_status, lookup_body = self._request(
                server, "GET", "/api/booking?pnr=" + ticket["pnr"]
            )
            self.assertEqual(lookup_status, 200)
            self.assertEqual(json.loads(lookup_body)["passengers"][0]["seat_code"], seat_code)

            refreshed = next(
                item for item in app.search_trains("MS", "MDU", train["journey_date"])
                if item["train_no"] == train["train_no"]
            )
            updated_category = next(item for item in refreshed["classes"] if item["code"] == category["code"])
            self.assertNotIn(seat_code, updated_category["seats"])

            duplicate = self._payload(
                train, category, seat_code, "test-duplicate-" + uuid.uuid4().hex,
                "Duplicate Seat " + uuid.uuid4().hex[:8],
            )
            duplicate_status, duplicate_body = self._request(server, "POST", "/api/book", duplicate)
            self.assertEqual(duplicate_status, 409, duplicate_body.decode("utf-8"))
            self.assertIn("no longer available", json.loads(duplicate_body)["error"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            self._cleanup(request_key, run_id, run_was_existing)

    def test_database_failure_rolls_back_passenger_booking_and_seat_rows(self):
        train, category, seat_code, run_id, run_was_existing = self._run_and_free_seat()
        request_key = "test-rollback-" + uuid.uuid4().hex
        name = "Rollback Test " + uuid.uuid4().hex[:10]
        payload = self._payload(train, category, seat_code, request_key, name)
        original_execute = app.db_execute

        def fail_after_booking_insert(conn, sql, params=()):
            if "INSERT INTO booking_seats" in sql:
                raise RuntimeError("forced insert failure for rollback test")
            return original_execute(conn, sql, params)

        try:
            with patch.object(app, "db_execute", side_effect=fail_after_booking_insert):
                with self.assertRaisesRegex(RuntimeError, "forced insert failure"):
                    app.create_booking(payload)
            conn = app.connect_db()
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT COUNT(*) FROM bookings WHERE request_key = %s", (request_key,))
                self.assertEqual(cursor.fetchone()[0], 0)
                cursor.execute("SELECT COUNT(*) FROM passengers WHERE full_name = %s", (name,))
                self.assertEqual(cursor.fetchone()[0], 0)
                cursor.close()
            finally:
                conn.close()
        finally:
            self._cleanup(request_key, run_id, run_was_existing)


if __name__ == "__main__":
    unittest.main(verbosity=2)

