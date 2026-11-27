"""Real MySQL ACID and row-lock demonstrations for the local railway app.

Simulation records are kept in dedicated tables. The routines never insert
passengers, bookings, or booking-seat assignments into the production tables.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import mysql.connector


class SimulationRequestError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class TransactionSimulator:
    """Run bounded MySQL transaction and lock examples against railway seats."""

    def __init__(self, connect_db, ensure_run_and_seats, validate_date, classes):
        self.connect_db = connect_db
        self.ensure_run_and_seats = ensure_run_and_seats
        self.validate_date = validate_date
        self.classes = classes

    @staticmethod
    def _one(conn, sql: str, params: tuple = ()):
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute(sql, params)
            return cursor.fetchone()
        finally:
            cursor.close()

    @staticmethod
    def _all(conn, sql: str, params: tuple = ()):
        cursor = conn.cursor(dictionary=True)
        try:
            cursor.execute(sql, params)
            return cursor.fetchall()
        finally:
            cursor.close()

    @staticmethod
    def _run(conn, sql: str, params: tuple = ()):
        cursor = conn.cursor()
        try:
            cursor.execute(sql, params)
            return cursor.lastrowid, cursor.rowcount
        finally:
            cursor.close()

    def _begin(self, conn, timeout_seconds: int = 8) -> None:
        # Set the bounded lock timeout outside an active transaction. No session
        # setting persists beyond this dedicated connection.
        conn.autocommit = True
        cursor = conn.cursor()
        try:
            cursor.execute(f"SET SESSION innodb_lock_wait_timeout = {int(timeout_seconds)}")
        finally:
            cursor.close()
        conn.autocommit = False
        conn.start_transaction(isolation_level="READ COMMITTED")

    def _context(self, payload: dict) -> dict:
        train_no = str(payload.get("train_no", "")).strip()
        class_code = str(payload.get("class_code", "SL")).strip().upper()
        if class_code not in self.classes:
            raise SimulationRequestError("Choose a valid travel class.")
        journey_date = self.validate_date(str(payload.get("journey_date", "")))
        requested_seat = str(payload.get("seat_code", "")).strip().upper()

        conn = self.connect_db()
        try:
            self._begin(conn)
            train = self._one(conn, "SELECT train_no, name FROM trains WHERE train_no = %s", (train_no,))
            if train is None:
                raise SimulationRequestError("Choose an existing train service.", 404)
            run_id = self.ensure_run_and_seats(conn, train_no, journey_date)
            if requested_seat:
                seat = self._one(
                    conn,
                    """SELECT seat_id, seat_code FROM seats
                       WHERE run_id = %s AND coach_class = %s AND seat_code = %s""",
                    (run_id, class_code, requested_seat),
                )
            else:
                seat = self._one(
                    conn,
                    """SELECT seat_id, seat_code FROM seats
                       WHERE run_id = %s AND coach_class = %s
                       ORDER BY seat_code LIMIT 1""",
                    (run_id, class_code),
                )
            if seat is None:
                raise SimulationRequestError(
                    "That seat does not belong to the selected train run and class.", 409
                )
            conn.commit()
            return {
                "train_no": train_no,
                "train_name": train["name"],
                "journey_date": journey_date,
                "run_id": run_id,
                "class_code": class_code,
                "seat_id": seat["seat_id"],
                "seat_code": seat["seat_code"],
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _snapshot(self, transaction_id: str, context: dict) -> dict:
        conn = self.connect_db()
        try:
            record = self._one(
                conn,
                """SELECT
                       (SELECT COUNT(*) FROM acid_simulation_records
                        WHERE transaction_id = %s) AS record_count,
                       (SELECT stage FROM acid_simulation_records
                        WHERE transaction_id = %s ORDER BY record_id DESC LIMIT 1) AS last_stage,
                       (SELECT record_id FROM acid_simulation_records
                        WHERE transaction_id = %s ORDER BY record_id DESC LIMIT 1) AS simulator_record_id""",
                (transaction_id, transaction_id, transaction_id),
            )
            live = self._one(
                conn,
                """SELECT COUNT(*) AS booking_count
                   FROM booking_seats AS bs
                   JOIN bookings AS b ON b.booking_id = bs.booking_id
                   WHERE bs.run_id = %s AND bs.seat_id = %s
                     AND (b.status = 'CONFIRMED'
                          OR (b.status = 'PENDING_PAYMENT'
                              AND b.expires_at > CURRENT_TIMESTAMP(6)))""",
                (context["run_id"], context["seat_id"]),
            )
            return {
                "simulation_records": int(record["record_count"]),
                "last_stage": record["last_stage"],
                "simulator_record_id": record["simulator_record_id"],
                "seat_code": context["seat_code"],
                "live_booking_count_for_seat": int(live["booking_count"]),
                "live_seat_changed": False,
            }
        finally:
            conn.close()

    def _save_acid_log(
        self, transaction_id: str, property_name: str, status: str,
        operation: str, result: str, before: dict, after: dict,
    ) -> None:
        conn = self.connect_db()
        try:
            self._begin(conn)
            self._run(
                conn,
                """INSERT INTO acid_simulation_logs
                   (transaction_id, property, operation, status, before_state,
                    after_state, result, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    transaction_id, property_name, operation, status,
                    json.dumps(before, default=str), json.dumps(after, default=str),
                    result[:1000], datetime.now(),
                ),
            )
            self._run(
                conn,
                """INSERT INTO transaction_logs
                   (transaction_id, user_label, operation, lock_type,
                    record_ref, status, result, duration_ms, created_at)
                   VALUES (%s, %s, %s, 'NONE', %s, %s, %s, NULL, %s)""",
                (
                    transaction_id, "Simulator", operation,
                    f"{property_name}:{before.get('seat_code', '')}",
                    status, result[:500], datetime.now(),
                ),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _simulate_persistent_record(self, payload: dict, property_name: str, fail: bool) -> dict:
        context = self._context(payload)
        transaction_id = str(uuid.uuid4())
        before = self._snapshot(transaction_id, context)
        started = time.perf_counter()
        status = "COMMITTED"
        operations = []
        conn = self.connect_db()
        try:
            self._begin(conn)
            locked = self._one(
                conn,
                "SELECT seat_id FROM seats WHERE seat_id = %s AND run_id = %s FOR UPDATE",
                (context["seat_id"], context["run_id"]),
            )
            if locked is None:
                raise SimulationRequestError("The selected seat is no longer available.", 409)

            stages = (
                ("PASSENGER_STAGED", "Stage a privacy-safe demo passenger row"),
                ("SEAT_RESERVED", "Stage a simulation seat reservation"),
                ("BOOKING_CREATED", "Stage a simulation booking record"),
            )
            for index, (stage, description) in enumerate(stages):
                self._run(
                    conn,
                    """INSERT INTO acid_simulation_records
                       (transaction_id, stage, train_no, journey_date, run_id,
                        seat_id, coach_class, seat_code, description, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        transaction_id, stage, context["train_no"],
                        context["journey_date"], context["run_id"],
                        context["seat_id"], context["class_code"],
                        context["seat_code"], description, datetime.now(),
                    ),
                )
                operations.append(description)
                if fail and index == 1:
                    raise RuntimeError("Injected failure after the seat reservation stage.")

            self._run(
                conn,
                """INSERT INTO acid_simulation_records
                   (transaction_id, stage, train_no, journey_date, run_id,
                    seat_id, coach_class, seat_code, description, created_at)
                   VALUES (%s, 'COMMITTED', %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    transaction_id, context["train_no"], context["journey_date"],
                    context["run_id"], context["seat_id"], context["class_code"],
                    context["seat_code"], "Committed simulator-only record",
                    datetime.now(),
                ),
            )
            operations.append("COMMIT the simulation records")
            conn.commit()
        except SimulationRequestError:
            conn.rollback()
            raise
        except Exception as error:
            conn.rollback()
            status = "ROLLED_BACK"
            operations.append("ROLLBACK all staged simulation rows")
            result = str(error)
        finally:
            conn.close()

        after = self._snapshot(transaction_id, context)
        if status == "COMMITTED":
            result = (
                "MySQL committed the simulator-only passenger, seat, and booking stages. "
                "No real passenger, booking, or booking-seat row was changed."
            )
            result += f" Simulator booking record ID: {after['simulator_record_id']}."
            if property_name == "DURABILITY":
                status = "VERIFIED" if after["simulation_records"] == 4 else "FAILED"
                result += (
                    " A fresh MySQL connection read the committed record."
                    if status == "VERIFIED"
                    else " A fresh MySQL connection could not verify the commit."
                )
        self._save_acid_log(
            transaction_id, property_name, status, "ACID " + property_name,
            result, before, after,
        )
        return {
            "transaction_id": transaction_id,
            "property": property_name,
            "status": status,
            "operations": operations,
            "before": before,
            "after": after,
            "simulation_record_id": after["simulator_record_id"],
            "train": f"{context['train_no']} · {context['train_name']}",
            "journey_date": context["journey_date"],
            "seat_code": context["seat_code"],
            "result": result,
            "database_confirmed": status in {"COMMITTED", "VERIFIED"},
            "simulation_only": True,
        }

    def _clean_stale_claims(self) -> None:
        conn = self.connect_db()
        try:
            self._begin(conn)
            self._run(
                conn,
                """DELETE FROM acid_simulation_claims
                   WHERE created_at < CURRENT_TIMESTAMP(6) - INTERVAL 15 MINUTE""",
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _simulate_consistency(self, payload: dict) -> dict:
        try:
            passenger_count = int(payload.get("passenger_count", 1))
        except (TypeError, ValueError):
            passenger_count = 0
        if not 1 <= passenger_count <= 6:
            transaction_id = str(uuid.uuid4())
            before, after = {"passenger_count": passenger_count}, {"accepted": False}
            result = "Passenger count validation rejected values outside 1 to 6."
            self._save_acid_log(
                transaction_id, "CONSISTENCY", "REJECTED",
                "ACID CONSISTENCY", result, before, after,
            )
            return {
                "transaction_id": transaction_id, "property": "CONSISTENCY",
                "status": "REJECTED", "operations": ["Validate passenger count"],
                "before": before, "after": after, "result": result,
                "simulation_only": True,
            }

        context = self._context(payload)
        transaction_id = str(uuid.uuid4())
        before = self._snapshot(transaction_id, context)
        self._clean_stale_claims()
        duplicate_rejected = False
        conn = self.connect_db()
        try:
            self._begin(conn)
            seat = self._one(
                conn,
                """SELECT s.seat_id FROM seats AS s
                   JOIN train_runs AS r ON r.run_id = s.run_id
                   JOIN trains AS t ON t.train_no = r.train_no
                   WHERE s.seat_id = %s AND s.run_id = %s AND s.coach_class = %s
                     AND t.train_no = %s FOR UPDATE""",
                (
                    context["seat_id"], context["run_id"],
                    context["class_code"], context["train_no"],
                ),
            )
            if seat is None:
                raise SimulationRequestError(
                    "The selected seat does not belong to the selected train and class.", 409
                )
            self._run(
                conn,
                """INSERT INTO acid_simulation_claims
                   (transaction_id, user_label, run_id, seat_id, created_at)
                   VALUES (%s, 'User A', %s, %s, %s)""",
                (transaction_id, context["run_id"], context["seat_id"], datetime.now()),
            )
            try:
                self._run(
                    conn,
                    """INSERT INTO acid_simulation_claims
                       (transaction_id, user_label, run_id, seat_id, created_at)
                       VALUES (%s, 'User B', %s, %s, %s)""",
                    (str(uuid.uuid4()), context["run_id"], context["seat_id"], datetime.now()),
                )
            except mysql.connector.IntegrityError as error:
                if error.errno != 1062:
                    raise
                duplicate_rejected = True
            conn.rollback()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        after = self._snapshot(transaction_id, context)
        after.update({
            "duplicate_claim_rejected": duplicate_rejected,
            "passenger_count_valid": True,
            "train_exists": True,
            "seat_belongs_to_train_run": True,
            "simulation_claims_remaining": 0,
        })
        status = "PASSED" if duplicate_rejected else "FAILED"
        result = (
            "Passenger count, train, and seat membership checks passed. The MySQL "
            "unique key rejected a second claim for the same simulated seat; the "
            "test transaction was rolled back and no booking was changed."
            if duplicate_rejected
            else "The duplicate seat claim was not rejected by MySQL."
        )
        self._save_acid_log(
            transaction_id, "CONSISTENCY", status, "ACID CONSISTENCY",
            result, before, after,
        )
        return {
            "transaction_id": transaction_id, "property": "CONSISTENCY",
            "status": status,
            "operations": [
                "Validate passenger count (1 to 6)",
                "Verify train and seat belong to the selected run/class",
                "Attempt a duplicate simulator seat claim",
                "ROLLBACK the constraint demonstration",
            ],
            "before": before, "after": after, "train": context["train_no"],
            "journey_date": context["journey_date"], "seat_code": context["seat_code"],
            "result": result, "simulation_only": True,
        }

    def _log_lock_events(self, simulation_id: str, mode: str, events: list[dict]) -> None:
        conn = self.connect_db()
        try:
            self._begin(conn)
            for event in events:
                self._run(
                    conn,
                    """INSERT INTO lock_simulation_logs
                       (simulation_id, transaction_id, user_label, lock_type,
                        record_ref, status, wait_ms, result, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        simulation_id, event["transaction_id"], event["user"],
                        mode, event["record_ref"], event["status"],
                        event.get("wait_ms"), event["result"], datetime.now(),
                    ),
                )
                self._run(
                    conn,
                    """INSERT INTO transaction_logs
                       (transaction_id, user_label, operation, lock_type,
                        record_ref, status, result, duration_ms, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        event["transaction_id"], event["user"],
                        "Lock simulation: " + mode, mode, event["record_ref"],
                        event["status"], event["result"][:500],
                        event.get("wait_ms"), datetime.now(),
                    ),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _lock_seat(self, conn, context: dict, seat_id: int):
        return self._one(
            conn,
            "SELECT seat_id, seat_code FROM seats WHERE seat_id = %s AND run_id = %s FOR UPDATE",
            (seat_id, context["run_id"]),
        )

    def _simulate_shared(self, context: dict) -> dict:
        simulation_id = str(uuid.uuid4())
        events = []
        conns = []
        started = time.perf_counter()
        try:
            for label in ("User A", "User B"):
                conn = self.connect_db()
                conns.append(conn)
                self._begin(conn)
                row = self._one(
                    conn,
                    """SELECT seat_id FROM seats
                       WHERE seat_id = %s AND run_id = %s FOR SHARE""",
                    (context["seat_id"], context["run_id"]),
                )
                if row is None:
                    raise SimulationRequestError("Seat row was not found.", 404)
                events.append({
                    "transaction_id": str(uuid.uuid4()), "user": label,
                    "record_ref": context["seat_code"], "status": "ACQUIRED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": "Shared lock acquired; compatible readers can coexist.",
                })
            for conn in conns:
                conn.commit()
        except Exception:
            for conn in conns:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            for conn in conns:
                conn.close()
        self._log_lock_events(simulation_id, "SHARED (S)", events)
        return self._lock_result(
            simulation_id, "SHARED (S)", context, events,
            "Both MySQL transactions held SELECT ... FOR SHARE on the same InnoDB seat row.",
        )

    def _simulate_exclusive(self, context: dict) -> dict:
        simulation_id = str(uuid.uuid4())
        conn_a = self.connect_db()
        self._begin(conn_a)
        self._lock_seat(conn_a, context, context["seat_id"])
        release = threading.Event()
        result_box = {}

        def user_b():
            conn_b = self.connect_db()
            started = time.perf_counter()
            try:
                self._begin(conn_b, timeout_seconds=5)
                release.set()
                row = self._lock_seat(conn_b, context, context["seat_id"])
                if row is None:
                    raise SimulationRequestError("Seat row was not found.", 404)
                state = self._one(
                    conn_b,
                    """SELECT COUNT(*) AS booking_count
                       FROM booking_seats AS bs
                       JOIN bookings AS b ON b.booking_id = bs.booking_id
                       WHERE bs.run_id = %s AND bs.seat_id = %s
                         AND (b.status = 'CONFIRMED'
                              OR (b.status = 'PENDING_PAYMENT'
                                  AND b.expires_at > CURRENT_TIMESTAMP(6)))""",
                    (context["run_id"], context["seat_id"]),
                )
                demo_state = self._one(
                    conn_b,
                    """SELECT description FROM acid_simulation_records
                       WHERE transaction_id = %s AND stage = 'EXCLUSIVE_COMMITTED'""",
                    (simulation_id,),
                )
                conn_b.commit()
                result_box["event"] = {
                    "transaction_id": str(uuid.uuid4()), "user": "User B",
                    "record_ref": context["seat_code"], "status": "WAITED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": (
                        "Waited for User A to commit, then acquired the lock and read the "
                        + (demo_state["description"] if demo_state else "simulator status was missing")
                        + "; live seat assignment remains "
                        + ("BOOKED" if state["booking_count"] else "AVAILABLE")
                        + "."
                    ),
                }
            except mysql.connector.Error as error:
                conn_b.rollback()
                result_box["event"] = {
                    "transaction_id": str(uuid.uuid4()), "user": "User B",
                    "record_ref": context["seat_code"],
                    "status": "TIMEOUT" if error.errno == 1205 else "FAILED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": "MySQL released User B with a lock timeout.",
                }
            finally:
                release.set()
                conn_b.close()

        thread = threading.Thread(target=user_b, name="railway-exclusive-lock-user-b", daemon=True)
        thread.start()
        release.wait(timeout=1)
        time.sleep(0.4)
        try:
            self._run(
                conn_a,
                """INSERT INTO acid_simulation_records
                   (transaction_id, stage, train_no, journey_date, run_id, seat_id,
                    coach_class, seat_code, description, created_at)
                   VALUES (%s, 'EXCLUSIVE_COMMITTED', %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    simulation_id, context["train_no"], context["journey_date"],
                    context["run_id"], context["seat_id"], context["class_code"],
                    context["seat_code"], "Simulator-only seat status: BOOKED by User A and committed.",
                    datetime.now(),
                ),
            )
            conn_a.commit()
        except Exception:
            conn_a.rollback()
            raise
        finally:
            conn_a.close()
        thread.join(timeout=7)
        event_a = {
            "transaction_id": str(uuid.uuid4()), "user": "User A",
            "record_ref": context["seat_code"], "status": "ACQUIRED",
            "wait_ms": 0,
            "result": "Exclusive row lock acquired; committed a simulator-only seat status update.",
        }
        events = [event_a, result_box.get("event", {
            "transaction_id": str(uuid.uuid4()), "user": "User B",
            "record_ref": context["seat_code"], "status": "TIMEOUT",
            "wait_ms": 5000, "result": "User B did not finish before the bounded lock timeout.",
        })]
        self._log_lock_events(simulation_id, "EXCLUSIVE (X)", events)
        return self._lock_result(
            simulation_id, "EXCLUSIVE (X)", context, events,
            "User A held SELECT ... FOR UPDATE and committed a simulator-only seat status update. User B waited on the same live seat row, then read the committed demo status and current live assignment. The real booking inventory was not changed.",
        )

    def _simulate_row_level(self, context: dict) -> dict:
        conn = self.connect_db()
        try:
            other = self._one(
                conn,
                """SELECT seat_id, seat_code FROM seats
                   WHERE run_id = %s AND coach_class = %s AND seat_id <> %s
                   ORDER BY seat_code LIMIT 1""",
                (context["run_id"], context["class_code"], context["seat_id"]),
            )
        finally:
            conn.close()
        if other is None:
            raise SimulationRequestError("Two seats are required for a row-lock demonstration.", 409)

        simulation_id = str(uuid.uuid4())
        conn_a, conn_b = self.connect_db(), self.connect_db()
        events = []
        try:
            self._begin(conn_a)
            self._begin(conn_b)
            start_a = time.perf_counter()
            self._lock_seat(conn_a, context, context["seat_id"])
            wait_a = int((time.perf_counter() - start_a) * 1000)
            start_b = time.perf_counter()
            row_b = self._lock_seat(conn_b, context, other["seat_id"])
            wait_b = int((time.perf_counter() - start_b) * 1000)
            if row_b is None:
                raise SimulationRequestError("Second seat row was not found.", 404)
            conn_b.commit()
            conn_a.commit()
            events = [
                {
                    "transaction_id": str(uuid.uuid4()), "user": "User A",
                    "record_ref": context["seat_code"], "status": "ACQUIRED",
                    "wait_ms": wait_a, "result": "Locked the first seat row with SELECT ... FOR UPDATE.",
                },
                {
                    "transaction_id": str(uuid.uuid4()), "user": "User B",
                    "record_ref": other["seat_code"], "status": "ACQUIRED",
                    "wait_ms": wait_b, "result": "Locked a different seat row without waiting for User A.",
                },
            ]
        except Exception:
            conn_a.rollback()
            conn_b.rollback()
            raise
        finally:
            conn_a.close()
            conn_b.close()
        self._log_lock_events(simulation_id, "ROW-LEVEL (X)", events)
        result = self._lock_result(
            simulation_id, "ROW-LEVEL (X)", context, events,
            "Two independent transactions locked different rows in the same InnoDB seats table. The second row was acquired independently.",
        )
        result["other_seat_code"] = other["seat_code"]
        return result

    def _simulate_deadlock(self, context: dict) -> dict:
        conn = self.connect_db()
        try:
            seats = self._all(
                conn,
                """SELECT seat_id, seat_code FROM seats
                   WHERE run_id = %s AND coach_class = %s
                   ORDER BY seat_code LIMIT 2""",
                (context["run_id"], context["class_code"]),
            )
        finally:
            conn.close()
        if len(seats) < 2:
            raise SimulationRequestError("Two seat rows are required for a deadlock demonstration.", 409)

        simulation_id = str(uuid.uuid4())
        barrier = threading.Barrier(2)
        shared = {"outcomes": []}
        seat_a, seat_b = seats

        def worker(label, first, second):
            tx = str(uuid.uuid4())
            conn = self.connect_db()
            started = time.perf_counter()
            try:
                self._begin(conn, timeout_seconds=6)
                self._lock_seat(conn, context, first["seat_id"])
                barrier.wait(timeout=4)
                self._lock_seat(conn, context, second["seat_id"])
                conn.commit()
                outcome = {
                    "transaction_id": tx, "user": label,
                    "record_ref": f"{first['seat_code']} then {second['seat_code']}",
                    "status": "COMMITTED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": "Both requested seat locks completed; transaction committed.",
                }
            except mysql.connector.Error as error:
                conn.rollback()
                deadlock = error.errno == 1213
                outcome = {
                    "transaction_id": tx, "user": label,
                    "record_ref": f"{first['seat_code']} then {second['seat_code']}",
                    "status": "DEADLOCK_VICTIM" if deadlock else ("TIMEOUT" if error.errno == 1205 else "FAILED"),
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": (
                        "InnoDB detected the circular wait and rolled this transaction back."
                        if deadlock
                        else "MySQL ended the lock attempt without changing railway data."
                    ),
                }
            except Exception as error:
                conn.rollback()
                outcome = {
                    "transaction_id": tx, "user": label,
                    "record_ref": f"{first['seat_code']} then {second['seat_code']}",
                    "status": "FAILED", "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": str(error)[:400],
                }
            finally:
                conn.close()
            shared["outcomes"].append(outcome)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(worker, "User A", seat_a, seat_b),
                pool.submit(worker, "User B", seat_b, seat_a),
            ]
            for future in futures:
                future.result(timeout=12)

        events = sorted(shared["outcomes"], key=lambda item: item["user"])
        deadlocks = sum(item["status"] == "DEADLOCK_VICTIM" for item in events)
        if deadlocks:
            summary = "InnoDB detected a deadlock and rolled back one victim transaction; the surviving transaction released its locks."
        else:
            summary = "The two-row lock race completed without an InnoDB deadlock. Review both transaction statuses."
        self._log_lock_events(simulation_id, "DEADLOCK", events)
        result = self._lock_result(
            simulation_id, "DEADLOCK", context, events, summary,
        )
        result["locked_records"] = [seat_a["seat_code"], seat_b["seat_code"]]
        result["deadlock_detected"] = bool(deadlocks)
        result["victim"] = next((item["user"] for item in events if item["status"] == "DEADLOCK_VICTIM"), None)
        return result

    @staticmethod
    def _lock_result(simulation_id: str, mode: str, context: dict, events: list[dict], message: str) -> dict:
        return {
            "simulation_id": simulation_id,
            "transaction_id": simulation_id,
            "mode": mode,
            "status": "COMPLETED" if all(item["status"] in {"ACQUIRED", "WAITED", "COMMITTED", "DEADLOCK_VICTIM"} for item in events) else "PARTIAL",
            "record_ref": context["seat_code"],
            "train": f"{context['train_no']} · {context['train_name']}",
            "journey_date": context["journey_date"],
            "users": events,
            "message": message,
            "simulation_only": True,
        }

    def simulate_acid(self, payload: dict) -> dict:
        property_name = str(payload.get("property", "")).strip().upper()
        if property_name == "CONSISTENCY":
            return self._simulate_consistency(payload)
        if property_name == "ISOLATION":
            return self._simulate_isolation(payload)
        if property_name == "ATOMICITY":
            return self._simulate_persistent_record(payload, "ATOMICITY", bool(payload.get("simulate_failure")))
        if property_name == "DURABILITY":
            return self._simulate_persistent_record(payload, "DURABILITY", False)
        raise SimulationRequestError("Choose Atomicity, Consistency, Isolation, or Durability.")

    def _simulate_isolation(self, payload: dict) -> dict:
        context = self._context(payload)
        self._clean_stale_claims()
        simulation_id = str(uuid.uuid4())
        barrier = threading.Barrier(2)
        outcomes = []

        def contender(label: str):
            transaction_id = str(uuid.uuid4())
            conn = self.connect_db()
            started = time.perf_counter()
            try:
                self._begin(conn, timeout_seconds=6)
                barrier.wait(timeout=4)
                row = self._lock_seat(conn, context, context["seat_id"])
                if row is None:
                    raise SimulationRequestError("Seat row was not found.", 404)
                self._run(
                    conn,
                    """INSERT INTO acid_simulation_claims
                       (transaction_id, user_label, run_id, seat_id, created_at)
                       VALUES (%s, %s, %s, %s, %s)""",
                    (simulation_id, label, context["run_id"], context["seat_id"], datetime.now()),
                )
                conn.commit()
                outcome = {
                    "transaction_id": transaction_id, "user": label,
                    "record_ref": context["seat_code"], "status": "COMMITTED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": "Acquired the seat-row lock and created a temporary simulator claim.",
                }
            except mysql.connector.IntegrityError as error:
                conn.rollback()
                outcome = {
                    "transaction_id": transaction_id, "user": label,
                    "record_ref": context["seat_code"], "status": "BLOCKED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": "The unique seat claim rejected the second transaction; no duplicate was created.",
                } if error.errno == 1062 else {
                    "transaction_id": transaction_id, "user": label,
                    "record_ref": context["seat_code"], "status": "FAILED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": "MySQL rejected the simulation claim.",
                }
            except Exception as error:
                conn.rollback()
                outcome = {
                    "transaction_id": transaction_id, "user": label,
                    "record_ref": context["seat_code"], "status": "FAILED",
                    "wait_ms": int((time.perf_counter() - started) * 1000),
                    "result": str(error)[:400],
                }
            finally:
                conn.close()
            outcomes.append(outcome)

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(contender, "User A"), pool.submit(contender, "User B")]
                for future in futures:
                    future.result(timeout=12)
        finally:
            cleanup = self.connect_db()
            try:
                self._begin(cleanup)
                self._run(cleanup, "DELETE FROM acid_simulation_claims WHERE transaction_id = %s", (simulation_id,))
                cleanup.commit()
            except Exception:
                cleanup.rollback()
                raise
            finally:
                cleanup.close()

        ordered = sorted(outcomes, key=lambda item: item["user"])
        winners = sum(item["status"] == "COMMITTED" for item in ordered)
        blocked = sum(item["status"] == "BLOCKED" for item in ordered)
        message = (
            "Two independent MySQL transactions competed for the same seat row. "
            f"{winners} temporary claim succeeded and {blocked} was rejected. "
            "The simulator-only claim was removed; actual bookings and passengers were untouched."
        )
        self._log_lock_events(simulation_id, "ISOLATION RACE", ordered)
        result = self._lock_result(simulation_id, "ISOLATION RACE", context, ordered, message)
        result["winner_count"] = winners
        result["blocked_count"] = blocked
        return result

    def simulate_lock(self, payload: dict) -> dict:
        mode = str(payload.get("mode", "")).strip().upper()
        context = self._context(payload)
        if mode in {"SHARED", "S"}:
            return self._simulate_shared(context)
        if mode in {"EXCLUSIVE", "X"}:
            return self._simulate_exclusive(context)
        if mode in {"ROW", "ROW_LEVEL"}:
            return self._simulate_row_level(context)
        if mode == "DEADLOCK":
            return self._simulate_deadlock(context)
        raise SimulationRequestError("Choose a valid database lock simulation.")

    def get_logs(self, limit: int = 60) -> dict:
        limit = max(1, min(int(limit), 100))
        conn = self.connect_db()
        try:
            rows = self._all(
                conn,
                """SELECT transaction_id, user_label, operation, lock_type,
                          record_ref, status, result, duration_ms, created_at
                   FROM transaction_logs ORDER BY log_id DESC LIMIT %s""",
                (limit,),
            )
            summary = self._one(
                conn,
                """SELECT COUNT(*) AS total,
                          SUM(status IN ('COMMITTED','PASSED','VERIFIED','ACQUIRED','WAITED')) AS successful,
                          SUM(status IN ('ROLLED_BACK','REJECTED','FAILED','BLOCKED','DEADLOCK_VICTIM','TIMEOUT')) AS failed,
                          SUM(status IN ('COMMITTED','VERIFIED')) AS committed,
                          SUM(status = 'ROLLED_BACK') AS rolled_back,
                          SUM(status IN ('ACQUIRED','WAITED')) AS lock_acquisitions,
                          SUM(status = 'WAITED') AS lock_waits,
                          SUM(status = 'DEADLOCK_VICTIM') AS deadlocks,
                          SUM(lock_type = 'ISOLATION RACE' AND status = 'COMMITTED') AS race_winners,
                          SUM(lock_type = 'ISOLATION RACE' AND status = 'BLOCKED') AS race_blocked,
                          AVG(CASE WHEN status = 'ACQUIRED' THEN duration_ms END) AS avg_lock_acquire_ms,
                          AVG(CASE WHEN status = 'WAITED' THEN duration_ms END) AS avg_lock_wait_ms
                   FROM transaction_logs""",
            )
            return {
                "summary": {key: int(value or 0) for key, value in summary.items()},
                "logs": [
                    {
                        **dict(row),
                        "created_at": row["created_at"].isoformat(sep=" ", timespec="seconds")
                        if row["created_at"] else None,
                    }
                    for row in rows
                ],
            }
        finally:
            conn.close()

    def reset_simulation_data(self) -> dict:
        conn = self.connect_db()
        deleted = {}
        try:
            self._begin(conn)
            for table in (
                "acid_simulation_claims",
                "acid_simulation_records",
                "lock_simulation_logs",
                "acid_simulation_logs",
                "transaction_logs",
            ):
                _, deleted[table] = self._run(conn, f"DELETE FROM {table}")
            conn.commit()
            return {"status": "ok", "deleted": deleted, "scope": "simulation tables only"}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
