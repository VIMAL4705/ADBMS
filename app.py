"""Tamil Nadu Railway Booking & Transaction Management coursework demo."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import traceback
import uuid
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATA_DIR = ROOT / "data"
ENV_FILE = ROOT / ".env"
MAX_BOOKING_DAYS = 120


def load_project_env() -> None:
    """Load only the local MySQL settings needed by this application."""
    if not ENV_FILE.is_file():
        return
    # Project-owned MySQL settings remain authoritative over stale terminal
    # variables. Payment credentials are intentionally not loaded or used.
    for name, value in dotenv_values(ENV_FILE, encoding="utf-8").items():
        if value is not None and name.startswith("MYSQL_"):
            os.environ[name] = value


load_project_env()

# Import the database client only after loading the project .env.
import mysql.connector

CLASSES = {
    "SL": {"label": "Sleeper", "coach": "S1", "seats": 12, "rate": 0.75},
    "3A": {"label": "AC 3 Tier", "coach": "B1", "seats": 8, "rate": 1.45},
    "2A": {"label": "AC 2 Tier", "coach": "A1", "seats": 4, "rate": 2.10},
}
GENDERS = {
    "FEMALE": "Female",
    "MALE": "Male",
    "OTHER": "Other",
    "PREFER_NOT_TO_SAY": "Prefer not to say",
}

# Train names, numbers, and endpoint pairs are real services. Intermediate
# stop sequences, demo times, and demo distances are provided for coursework.
STATIONS = [
    ("MS", "Chennai Egmore", "Chennai"),
    ("MAS", "MGR Chennai Central", "Chennai"),
    ("TBM", "Tambaram", "Chennai"),
    ("CGL", "Chengalpattu Jn", "Chengalpattu"),
    ("VM", "Villupuram Jn", "Villupuram"),
    ("VRI", "Vriddhachalam Jn", "Vriddhachalam"),
    ("ALU", "Ariyalur", "Ariyalur"),
    ("TPJ", "Tiruchchirappalli Jn", "Tiruchchirappalli"),
    ("DG", "Dindigul Jn", "Dindigul"),
    ("MDU", "Madurai Jn", "Madurai"),
    ("AJJ", "Arakkonam Jn", "Arakkonam"),
    ("JTJ", "Jolarpettai Jn", "Jolarpettai"),
    ("SA", "Salem Jn", "Salem"),
    ("ED", "Erode Jn", "Erode"),
    ("TUP", "Tiruppur", "Tiruppur"),
    ("CBE", "Coimbatore Jn", "Coimbatore"),
]

TRAINS = [
    {
        "number": "12635",
        "name": "Vaigai Superfast Express",
        "origin": "MS",
        "destination": "MDU",
        "stops": [
            ("MS", 0, None, "13:15"), ("TBM", 25, "13:38", "13:40"),
            ("CGL", 56, "14:04", "14:06"), ("VM", 160, "15:20", "15:22"),
            ("VRI", 213, "16:10", "16:12"), ("ALU", 284, "17:05", "17:07"),
            ("TPJ", 336, "18:00", "18:05"), ("DG", 430, "19:25", "19:27"),
            ("MDU", 497, "20:40", None),
        ],
    },
    {
        "number": "12637",
        "name": "Pandian Superfast Express",
        "origin": "MS",
        "destination": "MDU",
        "stops": [
            ("MS", 0, None, "21:20"), ("TBM", 25, "21:43", "21:45"),
            ("CGL", 56, "22:09", "22:11"), ("VM", 160, "23:25", "23:27"),
            ("VRI", 213, "00:15", "00:17"), ("ALU", 284, "01:12", "01:14"),
            ("TPJ", 336, "02:10", "02:15"), ("DG", 430, "03:35", "03:37"),
            ("MDU", 497, "04:50", None),
        ],
    },
    {
        "number": "12653",
        "name": "Rockfort Express",
        "origin": "MS",
        "destination": "TPJ",
        "stops": [
            ("MS", 0, None, "22:30"), ("TBM", 25, "22:53", "22:55"),
            ("CGL", 56, "23:19", "23:21"), ("VM", 160, "00:35", "00:37"),
            ("VRI", 213, "01:25", "01:27"), ("ALU", 284, "02:22", "02:24"),
            ("TPJ", 336, "03:20", None),
        ],
    },
    {
        "number": "22675",
        "name": "Chozhan Superfast Express",
        "origin": "MS",
        "destination": "TPJ",
        "stops": [
            ("MS", 0, None, "08:00"), ("TBM", 25, "08:23", "08:25"),
            ("CGL", 56, "08:49", "08:51"), ("VM", 160, "10:05", "10:07"),
            ("VRI", 213, "10:55", "10:57"), ("ALU", 284, "11:52", "11:54"),
            ("TPJ", 336, "12:50", None),
        ],
    },
    {
        "number": "12673",
        "name": "Cheran Superfast Express",
        "origin": "MAS",
        "destination": "CBE",
        "stops": [
            ("MAS", 0, None, "22:00"), ("AJJ", 69, "23:05", "23:07"),
            ("JTJ", 214, "01:03", "01:05"), ("SA", 359, "03:00", "03:05"),
            ("ED", 430, "04:10", "04:12"), ("TUP", 481, "04:55", "04:57"),
            ("CBE", 531, "05:40", None),
        ],
    },
]

SCHEMA = (ROOT / "schema.sql").read_text(encoding="utf-8")
PASSENGER_DETAILS_VIEW = (ROOT / "views.sql").read_text(encoding="utf-8")


class APIError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")


def database_name() -> str:
    name = os.getenv("MYSQL_DATABASE", "railway_booking")
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise RuntimeError("MYSQL_DATABASE must contain only letters, numbers, and underscores.")
    return name


def server_connection():
    return mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "localhost"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        connection_timeout=10,
        autocommit=True,
    )


def ensure_database() -> None:
    conn = server_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            f"CREATE DATABASE IF NOT EXISTS `{database_name()}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        cursor.close()
    finally:
        conn.close()


def connect_db():
    return mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "localhost"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        database=database_name(),
        connection_timeout=10,
        autocommit=False,
    )


def db_execute(conn, sql: str, params: tuple = ()):
    cursor = conn.cursor(dictionary=True)
    cursor.execute(sql.replace("?", "%s"), params)
    return cursor


def db_executemany(conn, sql: str, rows: list[tuple]) -> None:
    cursor = conn.cursor()
    cursor.executemany(sql.replace("?", "%s"), rows)
    cursor.close()


def initialize_database() -> None:
    ensure_database()
    conn = connect_db()
    try:
        for statement in SCHEMA.split(";"):
            if statement.strip():
                db_execute(conn, statement)
        migrate_legacy_timestamps(conn)
        migrate_passenger_gender(conn)
        migrate_booking_schema(conn)
        migrate_user_booking_link(conn)
        db_executemany(
            conn, "INSERT IGNORE INTO stations(code, name, city) VALUES (?, ?, ?)", STATIONS
        )
        for train in TRAINS:
            db_execute(
                conn,
                "INSERT IGNORE INTO trains(train_no, name, origin_code, destination_code) VALUES (?, ?, ?, ?)",
                (train["number"], train["name"], train["origin"], train["destination"]),
            )
            for stop_order, stop in enumerate(train["stops"]):
                station_code, km, arrival, departure = stop
                db_execute(
                    conn,
                    """INSERT IGNORE INTO train_stops
                       (train_no, stop_order, station_code, km_from_origin, arrival_time, departure_time)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (train["number"], stop_order, station_code, km, arrival, departure),
                )
        conn.commit()
        cursor = conn.cursor()
        cursor.execute(PASSENGER_DETAILS_VIEW)
        cursor.close()
    finally:
        conn.close()


def migrate_user_booking_link(conn) -> None:
    """Add optional ownership to legacy bookings without changing existing rows."""
    cursor = conn.cursor()
    schema = database_name()
    cursor.execute(
        "SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s "
        "AND TABLE_NAME='bookings' AND COLUMN_NAME='user_id'", (schema,)
    )
    if cursor.fetchone() is None:
        cursor.execute("ALTER TABLE bookings ADD COLUMN user_id BIGINT UNSIGNED NULL AFTER request_key")
    cursor.execute(
        "SELECT 1 FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=%s "
        "AND TABLE_NAME='bookings' AND CONSTRAINT_NAME='fk_booking_user'", (schema,)
    )
    if cursor.fetchone() is None:
        cursor.execute("ALTER TABLE bookings ADD CONSTRAINT fk_booking_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE SET NULL")
    cursor.execute("INSERT IGNORE INTO schema_migrations(version) VALUES (%s)", ("005_user_accounts",))
    conn.commit()
    cursor.close()


def normalize_email(value: str) -> str:
    email = str(value or "").strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise APIError("Enter a valid email address.")
    return email


def password_digest(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return "pbkdf2_sha256$310000$%s$%s" % (
        base64.urlsafe_b64encode(salt).decode().rstrip("="),
        base64.urlsafe_b64encode(digest).decode().rstrip("="),
    )


def password_matches(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt_text, digest_text = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(salt_text + "=" * (-len(salt_text) % 4))
        candidate = password_digest(password, salt)
        return hmac.compare_digest(candidate, encoded)
    except (ValueError, TypeError):
        return False


def migrate_legacy_timestamps(conn) -> None:
    """Upgrade earlier VARCHAR timestamps in-place without dropping records."""
    tables = (
        "stations", "trains", "train_stops", "train_runs", "passengers",
        "seats", "bookings", "cancellations",
    )
    cursor = conn.cursor()
    cursor.execute(
        "SELECT version FROM schema_migrations WHERE version = %s",
        ("001_datetime_audit_columns",),
    )
    if cursor.fetchone():
        cursor.close()
        return

    schema = database_name()
    for table in tables:
        cursor.execute(
            "SELECT COLUMN_NAME, DATA_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
            (schema, table),
        )
        columns = {name: data_type.lower() for name, data_type in cursor.fetchall()}
        if "created_at" in columns and columns["created_at"] not in {"datetime", "timestamp"}:
            cursor.execute(
                f"UPDATE `{table}` SET created_at = STR_TO_DATE(LEFT(REPLACE(CAST(created_at AS CHAR), 'T', ' '), 19), '%Y-%m-%d %H:%i:%s') "
                "WHERE created_at IS NOT NULL AND created_at <> ''"
            )
            cursor.execute(
                f"ALTER TABLE `{table}` MODIFY created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)"
            )
        if table == "bookings" and "cancelled_at" in columns and columns["cancelled_at"] not in {"datetime", "timestamp"}:
            cursor.execute(
                "UPDATE bookings SET cancelled_at = STR_TO_DATE(LEFT(REPLACE(CAST(cancelled_at AS CHAR), 'T', ' '), 19), '%Y-%m-%d %H:%i:%s') "
                "WHERE cancelled_at IS NOT NULL AND cancelled_at <> ''"
            )
            cursor.execute("ALTER TABLE bookings MODIFY cancelled_at DATETIME(6) NULL")
        if "updated_at" not in columns:
            cursor.execute(
                f"ALTER TABLE `{table}` ADD COLUMN updated_at DATETIME(6) NOT NULL "
                "DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"
            )

    cursor.execute(
        "INSERT IGNORE INTO schema_migrations(version) VALUES (%s)",
        ("001_datetime_audit_columns",),
    )
    conn.commit()
    cursor.close()


def migrate_passenger_gender(conn) -> None:
    """Add gender without dropping passengers already stored in MySQL."""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'passengers' AND COLUMN_NAME = 'gender'",
        (database_name(),),
    )
    if cursor.fetchone()[0] == 0:
        cursor.execute(
            "ALTER TABLE passengers ADD COLUMN gender "
            "ENUM('FEMALE','MALE','OTHER','PREFER_NOT_TO_SAY') "
            "NOT NULL DEFAULT 'PREFER_NOT_TO_SAY' AFTER phone"
        )
    cursor.execute(
        "INSERT IGNORE INTO schema_migrations(version) VALUES (%s)",
        ("002_passenger_gender",),
    )
    conn.commit()
    cursor.close()


def migrate_booking_schema(conn) -> None:
    """Prepare the booking tables for direct confirmed bookings, additively."""
    cursor = conn.cursor()
    schema = database_name()

    def column_exists(table: str, column: str) -> bool:
        cursor.execute(
            "SELECT 1 FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s",
            (schema, table, column),
        )
        return cursor.fetchone() is not None

    def unique_column_exists(table: str, column: str) -> bool:
        cursor.execute(
            "SELECT 1 FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s "
            "AND NON_UNIQUE = 0 LIMIT 1",
            (schema, table, column),
        )
        return cursor.fetchone() is not None

    cursor.execute(
        "ALTER TABLE bookings MODIFY pnr VARCHAR(16) NULL, "
        "MODIFY status ENUM('PENDING_PAYMENT','CONFIRMED','CANCELLED','EXPIRED','REFUND_PENDING') NOT NULL"
    )
    booking_columns = {
        "expires_at": "DATETIME(6) NULL",
        "confirmed_at": "DATETIME(6) NULL",
        "request_key": "VARCHAR(80) NULL",
    }
    for column, definition in booking_columns.items():
        if not column_exists("bookings", column):
            cursor.execute(f"ALTER TABLE bookings ADD COLUMN `{column}` {definition}")
    if not unique_column_exists("bookings", "request_key"):
        cursor.execute("ALTER TABLE bookings ADD UNIQUE KEY uq_bookings_request_key (request_key)")

    # Existing one-passenger bookings are represented in the new bridge tables;
    # duplicate imports are ignored, so startup and migration are repeatable.
    cursor.execute(
        "INSERT IGNORE INTO booking_passengers(booking_id, passenger_id) "
        "SELECT booking_id, passenger_id FROM bookings"
    )
    cursor.execute(
        "INSERT IGNORE INTO booking_seats(booking_id, passenger_id, seat_id, run_id, from_order, to_order) "
        "SELECT booking_id, passenger_id, seat_id, run_id, from_order, to_order FROM bookings"
    )
    cursor.execute("INSERT IGNORE INTO schema_migrations(version) VALUES (%s)", ("004_direct_confirmed_booking",))
    conn.commit()
    cursor.close()


def validate_date(value: str) -> str:
    try:
        journey_day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise APIError("Choose a valid journey date.")
    today = date.today()
    if journey_day < today:
        raise APIError("Journey date cannot be in the past.")
    if (journey_day - today).days > MAX_BOOKING_DAYS:
        raise APIError(f"This demo allows bookings up to {MAX_BOOKING_DAYS} days ahead.")
    return journey_day.isoformat()


def ensure_run_and_seats(conn, train_no: str, journey_date: str) -> int:
    train_exists = db_execute(conn, "SELECT 1 FROM trains WHERE train_no = ?", (train_no,)).fetchone()
    if train_exists is None:
        raise APIError("Train service not found.", 404)
    db_execute(
        conn,
        "INSERT IGNORE INTO train_runs(train_no, journey_date, created_at) VALUES (?, ?, ?)",
        (train_no, journey_date, now_iso()),
    )
    run_id = db_execute(conn,
        "SELECT run_id FROM train_runs WHERE train_no = ? AND journey_date = ?",
        (train_no, journey_date),
    ).fetchone()["run_id"]
    for class_code, config in CLASSES.items():
        db_executemany(
            conn,
            "INSERT IGNORE INTO seats(run_id, coach_class, seat_code) VALUES (?, ?, ?)",
            [
                (run_id, class_code, f"{config['coach']}-{number:02d}")
                for number in range(1, config["seats"] + 1)
            ],
        )
    return run_id


def route_orders(
    conn, train_no: str, from_code: str, to_code: str
) -> tuple[dict, dict]:
    from_stop = db_execute(conn,
        "SELECT * FROM train_stops WHERE train_no = ? AND station_code = ?",
        (train_no, from_code),
    ).fetchone()
    to_stop = db_execute(conn,
        "SELECT * FROM train_stops WHERE train_no = ? AND station_code = ?",
        (train_no, to_code),
    ).fetchone()
    if from_stop is None or to_stop is None or from_stop["stop_order"] >= to_stop["stop_order"]:
        raise APIError("That train does not travel between those stations in that direction.")
    return from_stop, to_stop


def available_seats(
    conn,
    run_id: int,
    class_code: str,
    from_order: int,
    to_order: int,
) -> list[dict]:
    return db_execute(conn,
        """SELECT s.seat_id, s.seat_code
           FROM seats AS s
           WHERE s.run_id = ? AND s.coach_class = ?
             AND NOT EXISTS (
                 SELECT 1
                 FROM booking_seats AS bs
                 JOIN bookings AS b ON b.booking_id = bs.booking_id
                 WHERE bs.run_id = s.run_id AND bs.seat_id = s.seat_id
                   AND (b.status = 'CONFIRMED'
                        OR (b.status = 'PENDING_PAYMENT' AND b.expires_at > CURRENT_TIMESTAMP(6)))
                   AND ? < bs.to_order AND ? > bs.from_order
             )
           ORDER BY s.seat_code""",
        (run_id, class_code, from_order, to_order),
    ).fetchall()


def calculate_fare(class_code: str, distance_km: int) -> int:
    raw = distance_km * CLASSES[class_code]["rate"]
    return max(120, int(round(raw / 10) * 10))


def search_trains(from_code: str, to_code: str, journey_date: str) -> list[dict]:
    conn = connect_db()
    try:
        conn.start_transaction()
        matches = db_execute(conn,
            """SELECT t.train_no, t.name,
                      fs.stop_order AS from_order, fs.km_from_origin AS from_km,
                      fs.departure_time AS departure_time,
                      ts.stop_order AS to_order, ts.km_from_origin AS to_km,
                      ts.arrival_time AS arrival_time,
                      s1.name AS from_name, s2.name AS to_name
               FROM trains AS t
               JOIN train_stops AS fs ON fs.train_no = t.train_no AND fs.station_code = ?
               JOIN train_stops AS ts ON ts.train_no = t.train_no AND ts.station_code = ?
               JOIN stations AS s1 ON s1.code = fs.station_code
               JOIN stations AS s2 ON s2.code = ts.station_code
               WHERE fs.stop_order < ts.stop_order
               ORDER BY fs.departure_time, t.train_no""",
            (from_code, to_code),
        ).fetchall()
        run_ids = {
            row["train_no"]: ensure_run_and_seats(conn, row["train_no"], journey_date)
            for row in matches
        }
        conn.commit()
        results = []
        for row in matches:
            distance = row["to_km"] - row["from_km"]
            classes = []
            for class_code, config in CLASSES.items():
                seats = available_seats(
                    conn, run_ids[row["train_no"]], class_code,
                    row["from_order"], row["to_order"],
                )
                classes.append({
                    "code": class_code,
                    "label": config["label"],
                    "available": len(seats),
                    "seats": [seat["seat_code"] for seat in seats],
                    "fare": calculate_fare(class_code, distance),
                })
            results.append({
                "train_no": row["train_no"],
                "name": row["name"],
                "from_name": row["from_name"],
                "to_name": row["to_name"],
                "from_code": from_code,
                "to_code": to_code,
                "departure_time": row["departure_time"] or "—",
                "arrival_time": row["arrival_time"] or "—",
                "journey_date": journey_date,
                "distance_km": distance,
                "classes": classes,
            })
        return results
    finally:
        conn.close()


def normalize_booking_payload(payload: dict) -> dict:
    raw_passengers = payload.get("passengers")
    if not isinstance(raw_passengers, list):
        raw_passengers = [payload]
    if not 1 <= len(raw_passengers) <= 6:
        raise APIError("A booking can include between 1 and 6 passengers.")
    passengers = []
    for index, raw in enumerate(raw_passengers, start=1):
        if not isinstance(raw, dict):
            raise APIError(f"Passenger {index} details are invalid.")
        full_name = str(raw.get("full_name", "")).strip()
        if len(full_name) < 2 or len(full_name) > 80:
            raise APIError(f"Enter passenger {index}'s name between 2 and 80 characters.")
        phone = "".join(ch for ch in str(raw.get("phone", "")) if ch.isdigit())
        if phone and not 7 <= len(phone) <= 15:
            raise APIError(f"Passenger {index}'s phone should contain 7 to 15 digits, or be left blank.")
        gender = str(raw.get("gender", "PREFER_NOT_TO_SAY")).strip().upper()
        if gender not in GENDERS:
            raise APIError(f"Choose a valid gender for passenger {index}.")
        passengers.append({"full_name": full_name, "phone": phone, "gender": gender})
    class_code = str(payload.get("class_code", "SL")).upper()
    if class_code not in CLASSES:
        raise APIError("Choose a valid travel class.")
    requested_seats = payload.get("seat_codes")
    if not isinstance(requested_seats, list):
        requested_seats = [payload.get("seat_code", "")]
    if len(requested_seats) != len(passengers):
        raise APIError("Choose one seat for each passenger.")
    requested_seats = [str(item or "").strip() for item in requested_seats]
    selected_seats = [seat for seat in requested_seats if seat]
    if len(set(selected_seats)) != len(selected_seats):
        raise APIError("Each passenger must have a different seat.")
    request_key = str(payload.get("request_key", "")).strip()
    if request_key and (len(request_key) > 80 or not re.fullmatch(r"[A-Za-z0-9_-]+", request_key)):
        raise APIError("Invalid booking request key.")
    return {
        "passengers": passengers,
        "train_no": str(payload.get("train_no", "")).strip(),
        "journey_date": validate_date(str(payload.get("journey_date", ""))),
        "from_code": str(payload.get("from_code", "")).strip().upper(),
        "to_code": str(payload.get("to_code", "")).strip().upper(),
        "class_code": class_code,
        "seat_codes": requested_seats,
        "request_key": request_key or uuid.uuid4().hex,
    }


def create_booking(payload: dict) -> dict:
    """Save and confirm the booking, passengers, and seats in one transaction."""
    request = normalize_booking_payload(payload)
    conn = connect_db()
    pnr = None
    try:
        conn.start_transaction(isolation_level="READ COMMITTED")
        run_id = ensure_run_and_seats(conn, request["train_no"], request["journey_date"])

        prior = db_execute(
            conn,
            "SELECT booking_id, pnr, status FROM bookings WHERE request_key = ? FOR UPDATE",
            (request["request_key"],),
        ).fetchone()
        if prior:
            conn.commit()
            if prior["status"] == "CONFIRMED" and prior["pnr"]:
                return lookup_booking(prior["pnr"])
            raise APIError("This booking request was already processed. Start a new booking search.", 409)

        start, end = route_orders(conn, request["train_no"], request["from_code"], request["to_code"])
        free_seats = available_seats(
            conn, run_id, request["class_code"], start["stop_order"], end["stop_order"]
        )
        free_by_code = {item["seat_code"]: item for item in free_seats}
        assigned_seats: list[dict | None] = [None] * len(request["passengers"])
        explicitly_selected = set()
        for index, requested in enumerate(request["seat_codes"]):
            if requested:
                seat = free_by_code.get(requested)
                if seat is None:
                    raise APIError(
                        f"Seat {requested} is no longer available. Search again for current availability.",
                        409,
                    )
                assigned_seats[index] = seat
                explicitly_selected.add(seat["seat_id"])
        remaining = [seat for seat in free_seats if seat["seat_id"] not in explicitly_selected]
        for index, requested in enumerate(request["seat_codes"]):
            if not requested and remaining:
                assigned_seats[index] = remaining.pop(0)
        if any(seat is None for seat in assigned_seats):
            raise APIError(
                "There are not enough seats for this passenger group. Search again for current availability.",
                409,
            )

        # Lock only the exact InnoDB seat rows being allocated. Different seats
        # on the same run can proceed concurrently. Recheck after the locks are
        # acquired because another transaction may have committed while waiting.
        for seat in sorted(assigned_seats, key=lambda item: item["seat_id"]):
            locked = db_execute(
                conn,
                """SELECT seat_id, seat_code FROM seats
                   WHERE seat_id = ? AND run_id = ? AND coach_class = ?
                   FOR UPDATE""",
                (seat["seat_id"], run_id, request["class_code"]),
            ).fetchone()
            if locked is None:
                raise APIError("A selected seat does not belong to this train run and class.", 409)
        still_free = {
            item["seat_id"]: item
            for item in available_seats(
                conn, run_id, request["class_code"], start["stop_order"], end["stop_order"]
            )
        }
        if any(seat["seat_id"] not in still_free for seat in assigned_seats):
            raise APIError(
                "A selected seat was booked while this request was waiting. Search again for current availability.",
                409,
            )
        assigned_seats = [still_free[seat["seat_id"]] for seat in assigned_seats]

        fare_per_passenger = calculate_fare(
            request["class_code"], end["km_from_origin"] - start["km_from_origin"]
        )
        total_fare = fare_per_passenger * len(request["passengers"])
        passenger_ids = []
        for passenger in request["passengers"]:
            passenger_cursor = db_execute(
                conn,
                "INSERT INTO passengers(full_name, phone, gender, created_at) VALUES (?, ?, ?, ?)",
                (passenger["full_name"], passenger["phone"], passenger["gender"], now_iso()),
            )
            passenger_ids.append(passenger_cursor.lastrowid)

        for _ in range(10):
            candidate = "TN" + secrets.token_hex(5).upper()
            if not db_execute(conn, "SELECT 1 FROM bookings WHERE pnr = ?", (candidate,)).fetchone():
                pnr = candidate
                break
        if pnr is None:
            raise APIError("Could not issue a unique PNR. Please submit the booking again.", 503)

        created_at = now_iso()
        booking_cursor = db_execute(
            conn,
            """INSERT INTO bookings
               (pnr, run_id, passenger_id, seat_id, from_order, to_order,
                coach_class, fare, status, created_at, confirmed_at, request_key, user_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED', ?, ?, ?, ?)""",
            (pnr, run_id, passenger_ids[0], assigned_seats[0]["seat_id"],
             start["stop_order"], end["stop_order"], request["class_code"],
             total_fare, created_at, created_at, request["request_key"], payload.get("user_id")),
        )
        booking_id = booking_cursor.lastrowid
        for passenger_id, seat in zip(passenger_ids, assigned_seats):
            db_execute(
                conn,
                "INSERT INTO booking_passengers(booking_id, passenger_id) VALUES (?, ?)",
                (booking_id, passenger_id),
            )
            db_execute(
                conn,
                """INSERT INTO booking_seats
                   (booking_id, passenger_id, seat_id, run_id, from_order, to_order)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (booking_id, passenger_id, seat["seat_id"], run_id,
                 start["stop_order"], end["stop_order"]),
            )
        conn.commit()
    except mysql.connector.IntegrityError as error:
        conn.rollback()
        if error.errno == 1062 and request["request_key"]:
            replay = connect_db()
            try:
                prior = db_execute(
                    replay,
                    "SELECT pnr, status FROM bookings WHERE request_key = ?",
                    (request["request_key"],),
                ).fetchone()
            finally:
                replay.close()
            if prior and prior["status"] == "CONFIRMED" and prior["pnr"]:
                return lookup_booking(prior["pnr"])
        if error.errno == 1062:
            raise APIError("This seat or request was already committed. Search again and retry.", 409) from None
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return lookup_booking(pnr)


def expire_stale_bookings() -> None:
    """Expire old temporary reservations after their stored expiry."""
    conn = connect_db()
    try:
        conn.start_transaction()
        db_execute(
            conn,
            """UPDATE bookings SET status = 'EXPIRED'
               WHERE status = 'PENDING_PAYMENT' AND expires_at IS NOT NULL
                 AND expires_at <= CURRENT_TIMESTAMP(6)""",
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def maintenance_loop() -> None:
    while True:
        time.sleep(30)
        try:
            expire_stale_bookings()
        except Exception:
            traceback.print_exc()


def lookup_booking(pnr: str) -> dict:
    normalized = str(pnr).strip().upper()
    if not normalized:
        raise APIError("Enter a PNR to look up.")
    conn = connect_db()
    try:
        row = db_execute(
            conn,
            """SELECT b.booking_id, b.pnr, b.status, b.fare, b.coach_class, b.created_at,
                      p.full_name, p.phone, p.gender, t.train_no, t.name AS train_name,
                      r.journey_date, seat.seat_code, c1.name AS from_name, c2.name AS to_name,
                      c1.code AS from_code, c2.code AS to_code
               FROM bookings AS b
               JOIN passengers AS p ON p.passenger_id = b.passenger_id
               JOIN train_runs AS r ON r.run_id = b.run_id
               JOIN trains AS t ON t.train_no = r.train_no
               JOIN seats AS seat ON seat.seat_id = b.seat_id
               JOIN stations AS c1 ON c1.code = (
                   SELECT station_code FROM train_stops WHERE train_no = t.train_no AND stop_order = b.from_order
               )
               JOIN stations AS c2 ON c2.code = (
                   SELECT station_code FROM train_stops WHERE train_no = t.train_no AND stop_order = b.to_order
               )
               WHERE b.pnr = ?""",
            (normalized,),
        ).fetchone()
        if row is None:
            raise APIError("No booking found for that PNR.", 404)
        passengers = db_execute(
            conn,
            """SELECT p.full_name, p.phone, p.gender, s.seat_code
               FROM booking_passengers bp
               JOIN passengers p ON p.passenger_id = bp.passenger_id
               LEFT JOIN booking_seats bs ON bs.booking_id = bp.booking_id AND bs.passenger_id = bp.passenger_id
               LEFT JOIN seats s ON s.seat_id = bs.seat_id
               WHERE bp.booking_id = ? ORDER BY bp.passenger_id""",
            (row["booking_id"],),
        ).fetchall()
        value = {
            key: (
                item.isoformat() if isinstance(item, (date, datetime))
                else float(item) if isinstance(item, Decimal)
                else item
            )
            for key, item in row.items()
        }
        value["passengers"] = [dict(passenger) for passenger in passengers]
        value["seats"] = [passenger["seat_code"] for passenger in passengers if passenger.get("seat_code")]
        return value
    finally:
        conn.close()


def cancel_booking(pnr: str) -> dict:
    normalized = str(pnr).strip().upper()
    if not normalized:
        raise APIError("Enter a PNR to cancel.")
    conn = connect_db()
    try:
        conn.start_transaction(isolation_level="READ COMMITTED")
        row = db_execute(
            conn,
            "SELECT booking_id, status FROM bookings WHERE pnr = ? FOR UPDATE",
            (normalized,),
        ).fetchone()
        if row is None:
            raise APIError("No booking found for that PNR.", 404)
        if row["status"] != "CONFIRMED":
            raise APIError("This booking is already cancelled or inactive.", 409)
        created_at = now_iso()
        db_execute(
            conn,
            "UPDATE bookings SET status = 'CANCELLED', cancelled_at = ? WHERE booking_id = ?",
            (created_at, row["booking_id"]),
        )
        db_execute(
            conn,
            """INSERT INTO cancellations(booking_id, reason, refund_amount, created_at)
               VALUES (?, ?, 0, ?)""",
            (row["booking_id"], "Passenger requested cancellation", created_at),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return lookup_booking(normalized)


def run_concurrency_demo(payload: dict) -> dict:
    train_no = str(payload.get("train_no", "")).strip()
    journey_date = validate_date(str(payload.get("journey_date", "")))
    from_code = str(payload.get("from_code", "")).strip().upper()
    to_code = str(payload.get("to_code", "")).strip().upper()
    class_code = str(payload.get("class_code", "SL")).upper()
    if class_code not in CLASSES:
        raise APIError("Choose a valid travel class.")

    conn = connect_db()
    try:
        conn.start_transaction(isolation_level="READ COMMITTED")
        run_id = ensure_run_and_seats(conn, train_no, journey_date)
        start, end = route_orders(conn, train_no, from_code, to_code)
        choices = available_seats(
            conn, run_id, class_code, start["stop_order"], end["stop_order"]
        )
        if not choices:
            raise APIError("No seats are available for this journey and class.", 409)
        contested_seat = choices[0]["seat_code"]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    gate = threading.Barrier(2)
    race_id = uuid.uuid4().hex
    request_keys = [f"race-{race_id}-a", f"race-{race_id}-b"]

    def contender(name: str, request_key: str) -> dict:
        gate.wait(timeout=5)
        conn = connect_db()
        try:
            conn.start_transaction(isolation_level="READ COMMITTED")
            db_execute(conn, "SELECT run_id FROM train_runs WHERE run_id = ? FOR UPDATE", (run_id,)).fetchone()
            start, end = route_orders(conn, train_no, from_code, to_code)
            free = available_seats(conn, run_id, class_code, start["stop_order"], end["stop_order"])
            seat = next((candidate for candidate in free if candidate["seat_code"] == contested_seat), None)
            if seat is None:
                conn.rollback()
                return {"passenger": name, "result": "BLOCKED", "message": "Seat already held"}
            passenger = db_execute(
                conn,
                "INSERT INTO passengers(full_name, phone, gender) VALUES (?, '', 'PREFER_NOT_TO_SAY')",
                (name,),
            )
            expiry = (datetime.now() + timedelta(minutes=1)).isoformat(sep=" ", timespec="seconds")
            booking = db_execute(
                conn,
                """INSERT INTO bookings
                   (pnr, run_id, passenger_id, seat_id, from_order, to_order, coach_class,
                    fare, status, expires_at, request_key)
                   VALUES (NULL, ?, ?, ?, ?, ?, ?, 0, 'PENDING_PAYMENT', ?, ?)""",
                (run_id, passenger.lastrowid, seat["seat_id"], start["stop_order"],
                end["stop_order"], class_code, expiry, request_key),
            )
            booking_id = booking.lastrowid
            db_execute(conn, "INSERT INTO booking_passengers(booking_id, passenger_id) VALUES (?, ?)", (booking_id, passenger.lastrowid))
            db_execute(
                conn,
                "INSERT INTO booking_seats(booking_id, passenger_id, seat_id, run_id, from_order, to_order) VALUES (?, ?, ?, ?, ?, ?)",
                (booking_id, passenger.lastrowid, seat["seat_id"], run_id, start["stop_order"], end["stop_order"]),
            )
            conn.commit()
            return {"passenger": name, "result": "RESERVED", "message": "Temporary ACID demo reservation"}
        finally:
            conn.close()

    outcomes = []
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(contender, "Race Demo Passenger A", request_keys[0]),
                pool.submit(contender, "Race Demo Passenger B", request_keys[1]),
            ]
            for future in futures:
                try:
                    outcomes.append(future.result())
                except Exception:
                    traceback.print_exc()
                    outcomes.append({"passenger": "Race contender", "result": "ERROR", "message": "Database transaction failed; no reservation was created"})
    finally:
        # Query by two unguessable request keys so even a thread that commits
        # and fails before returning is cleaned up. These keys are created here.
        conn = connect_db()
        try:
            conn.start_transaction()
            cursor = conn.cursor()
            cursor.execute("SELECT booking_id, passenger_id FROM bookings WHERE request_key IN (%s, %s)", tuple(request_keys))
            created = cursor.fetchall()
            created_booking_ids = [row[0] for row in created]
            passenger_ids = [row[1] for row in created]
            if created_booking_ids:
                placeholders = ",".join("%s" for _ in created_booking_ids)
                cursor.execute(f"DELETE FROM bookings WHERE booking_id IN ({placeholders})", tuple(created_booking_ids))
            if passenger_ids:
                passenger_marks = ",".join("%s" for _ in passenger_ids)
                cursor.execute(f"DELETE FROM passengers WHERE passenger_id IN ({passenger_marks})", tuple(passenger_ids))
            conn.commit()
            cursor.close()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    reserved_count = sum(1 for item in outcomes if item["result"] == "RESERVED")
    return {
        "seat_code": contested_seat,
        "message": f"Two concurrent transactions competed for one seat. {reserved_count} temporary hold(s) succeeded; the other request was blocked or failed. Demo rows were then removed.",
        "outcomes": outcomes,
    }


from transaction_simulator import SimulationRequestError, TransactionSimulator

TRANSACTION_SIMULATOR = TransactionSimulator(
    connect_db=connect_db,
    ensure_run_and_seats=ensure_run_and_seats,
    validate_date=validate_date,
    classes=CLASSES,
)


class RailwayHandler(BaseHTTPRequestHandler):
    server_version = "RailwayBookingDemo/1.0"

    def current_user(self):
        token = self.cookies().get("rail_session", "")
        if not re.fullmatch(r"[A-Fa-f0-9]{64}", token):
            return None
        conn = connect_db()
        try:
            row = db_execute(conn, """SELECT u.user_id, u.full_name, u.email, u.phone, u.account_status,
                       s.csrf_token FROM user_sessions s JOIN users u ON u.user_id=s.user_id
                       WHERE s.session_id=? AND s.expires_at > UTC_TIMESTAMP(6) AND u.account_status='ACTIVE'""",
                             (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def cookies(self):
        values = {}
        for part in self.headers.get("Cookie", "").split(";"):
            name, sep, value = part.strip().partition("=")
            if sep:
                values[name] = value
        return values

    def set_session_cookie(self, token: str, clear: bool = False):
        age = 0 if clear else 604800
        self.send_header("Set-Cookie", f"rail_session={token if not clear else ''}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}")

    def send_json(self, value: dict | list, status: int = 200) -> None:
        encoded = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(encoded)

    def send_static(self, filename: str) -> None:
        path = STATIC_DIR / filename
        if not path.is_file():
            self.send_error(404)
            return
        body = path.read_bytes()
        content_type = {
            "index.html": "text/html; charset=utf-8",
            "app.js": "text/javascript; charset=utf-8",
            "styles.css": "text/css; charset=utf-8",
        }[filename]
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 100_000:
                raise APIError("Request body is empty or too large.", 413)
            value = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise APIError("Request body must be valid JSON.")
        if not isinstance(value, dict):
            raise APIError("Request body must be a JSON object.")
        return value

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.send_static("index.html")
            return
        if parsed.path == "/static/app.js":
            self.send_static("app.js")
            return
        if parsed.path == "/static/styles.css":
            self.send_static("styles.css")
            return
        try:
            if parsed.path == "/api/auth/me":
                user = self.current_user()
                if not user:
                    self.send_json({"user": None})
                else:
                    self.send_json({"user": {k: user[k] for k in ("user_id", "full_name", "email", "phone")}})
                return
            if parsed.path == "/api/account/dashboard":
                user = self.current_user()
                if not user:
                    raise APIError("Sign in to view your account.", 401)
                conn = connect_db()
                try:
                    rows = db_execute(conn, """SELECT b.pnr,b.status,b.fare,b.created_at,r.journey_date,t.train_no,t.name AS train_name,
                        fs.name AS from_station,ts.name AS to_station, b.coach_class
                        FROM bookings b JOIN train_runs r ON r.run_id=b.run_id JOIN trains t ON t.train_no=r.train_no
                        JOIN train_stops fstop ON fstop.train_no=t.train_no AND fstop.stop_order=b.from_order
                        JOIN stations fs ON fs.code=fstop.station_code
                        JOIN train_stops tstop ON tstop.train_no=t.train_no AND tstop.stop_order=b.to_order
                        JOIN stations ts ON ts.code=tstop.station_code WHERE b.user_id=? ORDER BY b.created_at DESC""",
                        (user["user_id"],)).fetchall()
                    records = [dict(row) for row in rows]
                    for row in records:
                        row["created_at"] = str(row["created_at"])
                        row["journey_date"] = str(row["journey_date"])
                    self.send_json({"user": {k:user[k] for k in ("user_id","full_name","email","phone")}, "bookings": records,
                                    "total_bookings": len(records)})
                finally:
                    conn.close()
                return
            if parsed.path == "/api/stations":
                conn = connect_db()
                try:
                    rows = db_execute(conn, "SELECT code, name, city FROM stations ORDER BY name").fetchall()
                    self.send_json([dict(row) for row in rows])
                finally:
                    conn.close()
                return
            if parsed.path == "/api/search":
                query = parse_qs(parsed.query)
                from_code = query.get("from", [""])[0].strip().upper()
                to_code = query.get("to", [""])[0].strip().upper()
                journey_date = validate_date(query.get("date", [""])[0])
                if not from_code or not to_code or from_code == to_code:
                    raise APIError("Choose different boarding and destination stations.")
                self.send_json(search_trains(from_code, to_code, journey_date))
                return
            if parsed.path == "/api/booking":
                query = parse_qs(parsed.query)
                self.send_json(lookup_booking(query.get("pnr", [""])[0]))
                return
            if parsed.path.startswith("/api/bookings/"):
                pnr = parsed.path.rsplit("/", 1)[-1].strip()
                self.send_json(lookup_booking(pnr))
                return
            if parsed.path == "/api/health":
                conn = connect_db()
                try:
                    check = db_execute(conn, "SELECT 1 AS ok").fetchone()["ok"]
                finally:
                    conn.close()
                self.send_json({
                    "status": "ok",
                    "database": "MySQL",
                    "mysql_host": os.getenv("MYSQL_HOST", "localhost"),
                    "mysql_port": int(os.getenv("MYSQL_PORT", "3306")),
                    "mysql_database": database_name(),
                    "integrity": check,
                })
                return
            if parsed.path == "/api/simulations/catalog":
                conn = connect_db()
                try:
                    trains = db_execute(
                        conn,
                        "SELECT train_no, name FROM trains ORDER BY train_no",
                    ).fetchall()
                finally:
                    conn.close()
                self.send_json({
                    "trains": [dict(row) for row in trains],
                    "classes": [
                        {"code": code, "label": item["label"]}
                        for code, item in CLASSES.items()
                    ],
                })
                return
            if parsed.path == "/api/simulations/logs":
                self.send_json(TRANSACTION_SIMULATOR.get_logs())
                return
            self.send_error(404)
        except APIError as error:
            self.send_json({"error": error.message}, error.status)
        except SimulationRequestError as error:
            self.send_json({"error": error.message}, error.status)
        except mysql.connector.Error:
            traceback.print_exc()
            self.send_json({"error": "MySQL is unavailable. Check the local database service and connection settings."}, 503)
        except Exception:
            traceback.print_exc()
            self.send_json({"error": "Unexpected server error. See the terminal for details."}, 500)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        try:
            parsed = urlparse(self.path)
            payload = self.read_json()
            if parsed.path == "/api/auth/register":
                name = str(payload.get("full_name", "")).strip()
                phone = str(payload.get("phone", "")).strip()
                email = normalize_email(payload.get("email", ""))
                password = str(payload.get("password", ""))
                if not name or len(name) > 120 or len(phone) > 20 or not re.fullmatch(r"[0-9+() .-]*", phone):
                    raise APIError("Enter a name and a valid phone number (up to 20 characters).")
                if len(password) < 10 or len(password) > 128:
                    raise APIError("Password must be between 10 and 128 characters.")
                conn = connect_db()
                try:
                    cur = db_execute(conn, "INSERT INTO users(full_name,email,phone,password_hash) VALUES(?,?,?,?)",
                                     (name,email,phone,password_digest(password)))
                    user_id = cur.lastrowid
                    conn.commit()
                except mysql.connector.IntegrityError as error:
                    conn.rollback()
                    if error.errno == 1062:
                        raise APIError("An account with this email already exists.", 409) from None
                    raise
                finally:
                    conn.close()
                token = secrets.token_hex(32)
                conn = connect_db()
                try:
                    db_execute(conn,"INSERT INTO user_sessions(session_id,user_id,csrf_token,expires_at) VALUES(?,?,?,UTC_TIMESTAMP(6)+INTERVAL 7 DAY)",
                               (hashlib.sha256(token.encode()).hexdigest(),user_id,secrets.token_hex(32)))
                    conn.commit()
                finally:
                    conn.close()
                self.send_response(201); self.set_session_cookie(token)
                body=json.dumps({"user":{"user_id":user_id,"full_name":name,"email":email,"phone":phone}}).encode()
                self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(body))); self.send_header("Cache-Control","no-store"); self.end_headers(); self.wfile.write(body)
                return
            if parsed.path == "/api/auth/login":
                email = normalize_email(payload.get("email", "")); password = str(payload.get("password", ""))
                conn=connect_db()
                try:
                    user=db_execute(conn,"SELECT user_id,full_name,email,phone,password_hash,account_status FROM users WHERE email=?",(email,)).fetchone()
                finally: conn.close()
                if not user or user["account_status"] != "ACTIVE" or not password_matches(password,user["password_hash"]):
                    raise APIError("Email or password is incorrect.",401)
                token=secrets.token_hex(32); conn=connect_db()
                try:
                    db_execute(conn,"INSERT INTO user_sessions(session_id,user_id,csrf_token,expires_at) VALUES(?,?,?,UTC_TIMESTAMP(6)+INTERVAL 7 DAY)",
                               (hashlib.sha256(token.encode()).hexdigest(),user["user_id"],secrets.token_hex(32))); conn.commit()
                finally: conn.close()
                self.send_response(200); self.set_session_cookie(token)
                body=json.dumps({"user":{k:user[k] for k in ("user_id","full_name","email","phone")}}).encode()
                self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(body))); self.send_header("Cache-Control","no-store"); self.end_headers(); self.wfile.write(body)
                return
            if parsed.path == "/api/auth/logout":
                token=self.cookies().get("rail_session", "")
                if re.fullmatch(r"[A-Fa-f0-9]{64}", token):
                    conn=connect_db()
                    try: db_execute(conn,"DELETE FROM user_sessions WHERE session_id=?",(hashlib.sha256(token.encode()).hexdigest(),)); conn.commit()
                    finally: conn.close()
                self.send_response(200); self.set_session_cookie("",clear=True)
                body=b'{"ok":true}'; self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
                return
            if parsed.path == "/api/book":
                user=self.current_user()
                if not user: raise APIError("Sign in before making a booking.",401)
                payload["user_id"] = user["user_id"]
                self.send_json(create_booking(payload))
                return
            if parsed.path == "/api/cancel":
                self.send_json(cancel_booking(payload.get("pnr", "")))
                return
            if parsed.path == "/api/race":
                self.send_json(run_concurrency_demo(payload))
                return
            if parsed.path == "/api/simulations/acid":
                self.send_json(TRANSACTION_SIMULATOR.simulate_acid(payload))
                return
            if parsed.path == "/api/simulations/locks":
                self.send_json(TRANSACTION_SIMULATOR.simulate_lock(payload))
                return
            if parsed.path == "/api/simulations/reset":
                self.send_json(TRANSACTION_SIMULATOR.reset_simulation_data())
                return
            self.send_error(404)
        except APIError as error:
            self.send_json({"error": error.message}, error.status)
        except SimulationRequestError as error:
            self.send_json({"error": error.message}, error.status)
        except mysql.connector.Error:
            traceback.print_exc()
            self.send_json({"error": "MySQL is unavailable. Check the local database service and connection settings."}, 503)
        except Exception:
            traceback.print_exc()
            self.send_json({"error": "Unexpected server error. See the terminal for details."}, 500)

    def do_DELETE(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/bookings/"):
            self.send_error(404)
            return
        try:
            pnr = parsed.path.rsplit("/", 1)[-1].strip()
            self.send_json(cancel_booking(pnr))
        except APIError as error:
            self.send_json({"error": error.message}, error.status)
        except mysql.connector.Error:
            traceback.print_exc()
            self.send_json({"error": "MySQL is unavailable. Check the local database service and connection settings."}, 503)
        except Exception:
            traceback.print_exc()
            self.send_json({"error": "Unexpected server error. See the terminal for details."}, 500)

    def log_message(self, format_string: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {format_string % args}")


class RailwayHTTPServer(ThreadingHTTPServer):
    """Bind exclusively so two app processes cannot share a local web port."""

    allow_reuse_address = False


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Railway Booking coursework demo")
    parser.add_argument("--port", type=int, default=8000, help="local web server port (default: 8000)")
    parser.add_argument("--init-db-only", action="store_true", help="create/upgrade the MySQL schema and exit")
    args = parser.parse_args()
    initialize_database()
    if args.init_db_only:
        print(f"Initialized MySQL database {database_name()}.")
        return
    threading.Thread(target=maintenance_loop, name="railway-booking-maintenance", daemon=True).start()
    try:
        server = RailwayHTTPServer(("127.0.0.1", args.port), RailwayHandler)
    except OSError as error:
        if getattr(error, "winerror", None) == 10048 or error.errno in {48, 98, 10048}:
            raise SystemExit(
                f"Port {args.port} is already in use. Stop the existing Railway Booking System before starting another copy."
            ) from None
        raise
    print("Tamil Nadu Railway Booking & Transaction Management System")
    print(f"Website: http://127.0.0.1:{args.port}")
    print(f"MySQL database: {database_name()} on {os.getenv('MYSQL_HOST', 'localhost')}:{os.getenv('MYSQL_PORT', '3306')}")
    print("Press Ctrl+C to stop the server.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
