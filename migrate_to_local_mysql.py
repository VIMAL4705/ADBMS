r"""Back up and merge the existing railway database into local MySQL 3306.

Run from a VS Code terminal with the project environment:
    .\.venv\Scripts\python.exe migrate_to_local_mysql.py

The destination root password is requested with hidden console input. Existing
destination data is backed up and never updated or deleted. Duplicate rows are
skipped; incompatible table schemas or key conflicts are reported.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import shutil
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from getpass import getpass
from pathlib import Path

import mysql.connector

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
BACKUP_DIR = ROOT / "data" / "backups"
TARGET_HOST = "localhost"
TARGET_PORT = 3306
TARGET_USER = "root"
TARGET_DATABASE = "railway_booking"


class MigrationError(RuntimeError):
    pass


def load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = value[1:-1]
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def quote_identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise MigrationError(f"Unsafe MySQL identifier: {value!r}")
    return f"`{value}`"


def db_connect(config: dict[str, object], database: str | None = None):
    params = {
        "host": str(config["host"]),
        "port": int(config["port"]),
        "user": str(config["user"]),
        "password": str(config.get("password", "")),
        "connection_timeout": 10,
        "autocommit": False,
    }
    if database:
        params["database"] = database
    return mysql.connector.connect(**params)


def source_config(path: Path = ENV_FILE) -> dict[str, object]:
    values = load_env_file(path)
    return {
        "host": values.get("MYSQL_HOST", "localhost"),
        "port": values.get("MYSQL_PORT", "3306"),
        "user": values.get("MYSQL_USER", "root"),
        "password": values.get("MYSQL_PASSWORD", ""),
        "database": values.get("MYSQL_DATABASE", "railway_booking"),
    }


def table_inventory(conn, database: str) -> tuple[list[str], list[str]]:
    cursor = conn.cursor()
    cursor.execute(
        "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = %s ORDER BY TABLE_NAME",
        (database,),
    )
    rows = cursor.fetchall()
    cursor.close()
    base_tables = [name for name, kind in rows if kind == "BASE TABLE"]
    views = [name for name, kind in rows if kind == "VIEW"]
    return base_tables, views


def foreign_key_order(conn, database: str, tables: list[str]) -> list[str]:
    dependencies = {name: set() for name in tables}
    cursor = conn.cursor()
    cursor.execute(
        "SELECT TABLE_NAME, REFERENCED_TABLE_NAME "
        "FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL",
        (database,),
    )
    for child, parent in cursor.fetchall():
        if child in dependencies and parent in dependencies:
            dependencies[child].add(parent)
    cursor.close()

    preferred = [
        "schema_migrations", "stations", "trains", "train_stops", "train_runs",
        "passengers", "seats", "bookings", "payments", "cancellations",
    ]
    rank = {name: index for index, name in enumerate(preferred)}
    ordered: list[str] = []
    remaining = set(tables)
    while remaining:
        ready = [name for name in remaining if dependencies[name].issubset(ordered)]
        if not ready:
            raise MigrationError(
                "The source schema has a foreign-key cycle; no tables were imported."
            )
        ready.sort(key=lambda name: (rank.get(name, len(rank)), name))
        ordered.extend(ready)
        remaining.difference_update(ready)
    return ordered


def sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (datetime, date, time, timedelta)):
        return "'" + str(value).replace("'", "''") + "'"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "X'" + bytes(value).hex() + "'"
    if isinstance(value, str):
        return "CONVERT(X'" + value.encode("utf-8").hex() + "' USING utf8mb4)"
    raise TypeError(f"Cannot encode MySQL backup value of type {type(value).__name__}")


def create_source_backup(conn, database: str, stamp: str) -> tuple[Path, dict[str, int], list[str]]:
    tables, views = table_inventory(conn, database)
    order = foreign_key_order(conn, database, tables)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup_path = BACKUP_DIR / f"{database}-source-{stamp}.sql.gz"
    row_counts: dict[str, int] = {}

    with gzip.open(backup_path, "wt", encoding="utf-8", newline="\n") as output:
        output.write(f"-- Railway source backup; exported {datetime.now(timezone.utc).isoformat()}\n")
        output.write(f"-- Source database: {database}; base tables: {len(tables)}\n")
        output.write("SET NAMES utf8mb4;\n")
        output.write("SET FOREIGN_KEY_CHECKS=0;\n")
        output.write(
            f"CREATE DATABASE IF NOT EXISTS {quote_identifier(database)} "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n"
        )
        output.write(f"USE {quote_identifier(database)};\n\n")

        cursor = conn.cursor()
        for table in order:
            qtable = quote_identifier(table)
            cursor.execute(f"SHOW CREATE TABLE {qtable}")
            create_sql = cursor.fetchone()[1]
            create_sql = re.sub(
                r"^CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", create_sql, count=1
            )
            output.write(create_sql + ";\n")
            cursor.execute(f"SHOW COLUMNS FROM {qtable}")
            columns = [row[0] for row in cursor.fetchall()]
            qcolumns = ", ".join(quote_identifier(name) for name in columns)
            cursor.execute(f"SELECT * FROM {qtable}")
            count = 0
            while True:
                batch = cursor.fetchmany(500)
                if not batch:
                    break
                for row in batch:
                    values = ", ".join(sql_literal(value) for value in row)
                    output.write(f"INSERT INTO {qtable} ({qcolumns}) VALUES ({values});\n")
                    count += 1
            row_counts[table] = count
            output.write("\n")
        cursor.close()
        output.write("SET FOREIGN_KEY_CHECKS=1;\n")
    return backup_path, row_counts, views


def existing_database_names(conn) -> set[str]:
    cursor = conn.cursor()
    cursor.execute("SHOW DATABASES")
    names = {row[0] for row in cursor.fetchall()}
    cursor.close()
    return names


def table_signature(conn, database: str, table: str) -> dict[str, object]:
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,EXTRA "
        "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
        "ORDER BY ORDINAL_POSITION",
        (database, table),
    )
    columns = tuple(cursor.fetchall())
    cursor.execute(
        "SELECT INDEX_NAME,NON_UNIQUE,SEQ_IN_INDEX,COLUMN_NAME "
        "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
        "ORDER BY INDEX_NAME,SEQ_IN_INDEX",
        (database, table),
    )
    indexes = tuple(cursor.fetchall())
    cursor.execute(
        "SELECT COLUMN_NAME,REFERENCED_TABLE_NAME,REFERENCED_COLUMN_NAME "
        "FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
        "AND REFERENCED_TABLE_NAME IS NOT NULL ORDER BY COLUMN_NAME",
        (database, table),
    )
    foreign_keys = tuple(cursor.fetchall())
    cursor.execute(
        "SELECT ENGINE FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
        (database, table),
    )
    engine_row = cursor.fetchone()
    cursor.close()
    return {
        "columns": columns,
        "indexes": indexes,
        "foreign_keys": foreign_keys,
        "engine": engine_row[0] if engine_row else None,
    }


def ensure_passenger_gender(conn, database: str) -> None:
    """Add the new gender column in-place, keeping all existing passenger rows."""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME='passengers' AND COLUMN_NAME='gender'",
        (database,),
    )
    if cursor.fetchone()[0] == 0:
        cursor.execute(
            "ALTER TABLE passengers ADD COLUMN gender "
            "ENUM('FEMALE','MALE','OTHER','PREFER_NOT_TO_SAY') "
            "NOT NULL DEFAULT 'PREFER_NOT_TO_SAY' AFTER phone"
        )
    conn.commit()
    cursor.close()


def ensure_passenger_details_view(conn) -> None:
    """Create/update the passenger-to-booking view used by MySQL Workbench."""
    view_sql = (ROOT / "views.sql").read_text(encoding="utf-8").strip()
    cursor = conn.cursor()
    cursor.execute(view_sql)
    cursor.close()
    conn.commit()


def target_primary_keys(conn, database: str, table: str) -> list[str]:
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND CONSTRAINT_NAME='PRIMARY' "
        "ORDER BY ORDINAL_POSITION",
        (database, table),
    )
    result = [row[0] for row in cursor.fetchall()]
    cursor.close()
    return result


def target_columns(conn, database: str, table: str) -> list[str]:
    cursor = conn.cursor()
    cursor.execute(
        "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION",
        (database, table),
    )
    result = [row[0] for row in cursor.fetchall()]
    cursor.close()
    return result


def row_as_tuple(row: tuple, indexes: list[int]) -> tuple:
    return tuple(row[index] for index in indexes)


def ensure_destination_schema(source, target_server, target_config: dict[str, object],
                              database: str, tables: list[str]) -> tuple[object, set[str]]:
    target_server_cursor = target_server.cursor()
    target_server_cursor.execute(
        f"CREATE DATABASE IF NOT EXISTS {quote_identifier(database)} "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )
    target_server_cursor.close()
    target = db_connect(target_config, database)
    target_tables, _ = table_inventory(target, database)
    target_set = set(target_tables)
    if "passengers" in target_set:
        # Existing destination rows receive the non-null default. No records
        # are replaced or removed by this schema-only upgrade.
        ensure_passenger_gender(target, database)

    mismatches: list[str] = []
    for table in tables:
        if table in target_set:
            if table_signature(source, database, table) != table_signature(target, database, table):
                mismatches.append(table)
    if mismatches:
        target.close()
        raise MigrationError(
            "Destination tables have incompatible columns, indexes, foreign keys, or engine: "
            + ", ".join(mismatches)
            + ". No destination rows were changed. Review the destination backup before resolving."
        )

    source_cursor = source.cursor()
    target_cursor = target.cursor()
    for table in tables:
        if table in target_set:
            continue
        source_cursor.execute(f"SHOW CREATE TABLE {quote_identifier(table)}")
        create_sql = source_cursor.fetchone()[1]
        target_cursor.execute(create_sql)
    source_cursor.close()
    target_cursor.close()
    target.commit()
    return target, target_set


def destination_row_exists(target, database: str, table: str, columns: list[str],
                           primary_keys: list[str], source_row: tuple) -> bool:
    if not primary_keys:
        return False
    positions = [columns.index(name) for name in primary_keys]
    where = " AND ".join(f"{quote_identifier(name)}=%s" for name in primary_keys)
    params = row_as_tuple(source_row, positions)
    cursor = target.cursor()
    cursor.execute(
        f"SELECT * FROM {quote_identifier(table)} WHERE {where} LIMIT 1", params
    )
    existing = cursor.fetchone()
    cursor.close()
    return existing is not None and tuple(existing) == tuple(source_row)


def merge_rows(source, target, database: str, tables: list[str]) -> dict[str, dict[str, int]]:
    results: dict[str, dict[str, int]] = {}
    target.start_transaction()
    try:
        for table in tables:
            qtable = quote_identifier(table)
            src_cursor = source.cursor()
            src_cursor.execute(f"SELECT * FROM {qtable}")
            columns = [item[0] for item in src_cursor.description]
            qcolumns = ", ".join(quote_identifier(name) for name in columns)
            placeholders = ", ".join(["%s"] * len(columns))
            insert_sql = (
                f"INSERT IGNORE INTO {qtable} ({qcolumns}) VALUES ({placeholders})"
            )
            primary_keys = target_primary_keys(target, database, table)
            counts = {
                "source": 0, "inserted": 0, "identical_existing": 0,
                "unmigrated": 0, "unmigrated_keys": [],
            }
            target_cursor = target.cursor()
            while True:
                rows = src_cursor.fetchmany(500)
                if not rows:
                    break
                for row in rows:
                    counts["source"] += 1
                    target_cursor.execute(insert_sql, row)
                    if target_cursor.rowcount == 1:
                        counts["inserted"] += 1
                    elif destination_row_exists(target, database, table, columns, primary_keys, row):
                        counts["identical_existing"] += 1
                    else:
                        counts["unmigrated"] += 1
                        if primary_keys:
                            counts["unmigrated_keys"].append({
                                name: str(row[columns.index(name)]) for name in primary_keys
                            })
                        else:
                            counts["unmigrated_keys"].append({"row": counts["source"]})
            target_cursor.close()
            src_cursor.close()
            results[table] = counts
        target.commit()
    except Exception:
        target.rollback()
        raise
    return results


def database_counts(conn, database: str, tables: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    cursor = conn.cursor()
    for table in tables:
        cursor.execute(f"SELECT COUNT(*) FROM {quote_identifier(table)}")
        counts[table] = cursor.fetchone()[0]
    cursor.close()
    return counts


def write_application_env(password: str, database: str, stamp: str) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    env_backup = BACKUP_DIR / f".env-before-migration-{stamp}"
    if ENV_FILE.exists():
        shutil.copy2(ENV_FILE, env_backup)
    body = "\n".join([
        f"MYSQL_HOST={TARGET_HOST}",
        f"MYSQL_PORT={TARGET_PORT}",
        f"MYSQL_USER={TARGET_USER}",
        f"MYSQL_PASSWORD={json.dumps(password)}",
        f"MYSQL_DATABASE={database}",
        "",
    ])
    ENV_FILE.write_text(body, encoding="utf-8", newline="\n")
    return env_backup


def run_backup_only() -> int:
    source_cfg = source_config()
    database = str(source_cfg["database"])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    source = db_connect(source_cfg, database)
    try:
        backup_path, counts, views = create_source_backup(source, database, stamp)
    finally:
        source.close()
    print(f"Source backup created: {backup_path}")
    print("Source records by table:")
    for name, count in counts.items():
        print(f"  {name}: {count}")
    if views:
        print("Views (no stored rows): " + ", ".join(views))
    return 0


def run_migration(source_env_file: Path | None = None) -> int:
    source_cfg = source_config(source_env_file or ENV_FILE)
    database = str(source_cfg["database"])
    if database != TARGET_DATABASE:
        raise MigrationError(
            f"Existing .env database is {database!r}; expected {TARGET_DATABASE!r}. "
            "No database or configuration was changed."
        )
    if str(source_cfg["host"]).lower() == TARGET_HOST and int(source_cfg["port"]) == TARGET_PORT:
        print(".env already targets the requested local MySQL server; no import is needed.")
        target = db_connect(source_cfg, database)
        try:
            cursor = target.cursor()
            cursor.execute("SELECT DATABASE(), CURRENT_USER(), VERSION()")
            print("Target connection:", cursor.fetchone())
            tables, _ = table_inventory(target, database)
            print("Tables:", ", ".join(tables))
        finally:
            target.close()
        return 0

    destination_env = load_env_file(ENV_FILE)
    env_targets_destination = (
        destination_env.get("MYSQL_HOST", "localhost").lower() in {"localhost", "127.0.0.1"}
        and int(destination_env.get("MYSQL_PORT", "3306")) == TARGET_PORT
        and destination_env.get("MYSQL_USER", TARGET_USER) == TARGET_USER
        and "MYSQL_PASSWORD" in destination_env
    )
    if source_env_file is not None and env_targets_destination:
        target_password = destination_env["MYSQL_PASSWORD"]
        print("Using destination credentials from the existing .env (password hidden).")
    else:
        target_password = getpass("MySQL root password for localhost:3306 (hidden): ")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")

    source = db_connect(source_cfg, database)
    try:
        tables, views = table_inventory(source, database)
        if not tables:
            raise MigrationError(f"Source database {database!r} has no base tables.")
        order = foreign_key_order(source, database, tables)
        source_backup, source_counts, _ = create_source_backup(source, database, stamp)
        print(f"Source backup created before migration: {source_backup}")
        # Back up first, then upgrade the source schema so its passenger rows
        # can be copied with an explicit gender value and matching SQL shape.
        ensure_passenger_gender(source, database)
        source_counts = database_counts(source, database, order)
        print("Source records: " + json.dumps(source_counts, sort_keys=True))
        if views:
            print("Views (no stored rows): " + ", ".join(views))

        target_server_cfg = {
            "host": TARGET_HOST, "port": TARGET_PORT, "user": TARGET_USER,
            "password": target_password,
        }
        target_server = db_connect(target_server_cfg)
        try:
            cursor = target_server.cursor()
            cursor.execute("SELECT VERSION(), CURRENT_USER()")
            version, account = cursor.fetchone()
            print(f"Destination server: MySQL {version}; account {account}")
            target_databases = existing_database_names(target_server)
            target_exists = database in target_databases
            if target_exists:
                target_existing = db_connect(target_server_cfg, database)
                try:
                    target_tables, target_views = table_inventory(target_existing, database)
                    target_backup, target_counts, _ = create_source_backup(
                        target_existing, database, stamp + "-destination"
                    )
                    print(f"Destination backup created before migration: {target_backup}")
                    print("Destination records before import: " + json.dumps(target_counts, sort_keys=True))
                    if target_views:
                        print("Destination views: " + ", ".join(target_views))
                finally:
                    target_existing.close()
            else:
                print(f"Destination database {database!r} does not exist; it will be created.")

            target, before_tables = ensure_destination_schema(
                source, target_server, target_server_cfg, database, order
            )
            try:
                before_counts = database_counts(target, database, order)
                # The SELECTs above open an implicit read transaction because
                # the connector uses autocommit=False. Close it before the
                # explicit all-table import transaction starts.
                target.commit()
                merge_report = merge_rows(source, target, database, order)
                ensure_passenger_details_view(target)
                after_counts = database_counts(target, database, order)
            finally:
                target.close()
        finally:
            target_server.close()
    finally:
        source.close()

    report_path = BACKUP_DIR / f"{database}-migration-report-{stamp}.json"
    report = {
        "database": database,
        "destination": {"host": TARGET_HOST, "port": TARGET_PORT, "user": TARGET_USER},
        "tables": merge_report,
        "destination_counts_before": before_counts,
        "destination_counts_after": after_counts,
        "source_backup": str(source_backup),
        "unmigrated_total": sum(row["unmigrated"] for row in merge_report.values()),
    }
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Merge results by table:")
    for table, values in merge_report.items():
        print(
            f"  {table}: source={values['source']}, inserted={values['inserted']}, "
            f"already-identical={values['identical_existing']}, "
            f"unmigrated/conflict={values['unmigrated']}"
        )
    print(f"Migration report: {report_path}")
    if report["unmigrated_total"]:
        print("Some rows were skipped due to existing key/FK conflicts. .env was not changed; see the report.")
        return 2

    if source_env_file is not None:
        print(f"Re-sync complete from {source_env_file}; existing .env remains on localhost:3306/{database}.")
    else:
        env_backup = write_application_env(target_password, database, stamp)
        print(f"Application .env now targets localhost:3306/{database}; prior .env saved at {env_backup}.")
    print("No existing destination row was overwritten or deleted.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Back up and import the existing railway database into MySQL 3306")
    parser.add_argument("--backup-source-only", action="store_true", help="create a compressed SQL backup of the current .env database")
    parser.add_argument(
        "--source-env", type=Path,
        help="re-sync from a saved source .env while keeping the current target .env unchanged",
    )
    args = parser.parse_args()
    try:
        if args.backup_source_only and args.source_env:
            raise MigrationError("Use either --backup-source-only or --source-env, not both.")
        return run_backup_only() if args.backup_source_only else run_migration(args.source_env)
    except (MigrationError, mysql.connector.Error, OSError) as error:
        print(f"Migration stopped safely: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
