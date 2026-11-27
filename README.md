# Tamil Nadu Railway Booking System

This project is a local Python `http.server` website with a static HTML/CSS/JavaScript frontend and a MySQL database. It supports Tamil Nadu train search, passenger and seat selection, direct booking confirmation, PNR lookup, ticket display, cancellation, and interactive ACID and database-locking simulations. It does not connect to IRCTC. Train names and numbers are real services; schedules, distances, fares, and seat inventory are coursework data.

## Booking flow

1. Choose boarding station, destination, and journey date.
2. Select a train, travel class, passenger count, passenger details, and seats.
3. Submit **Confirm booking**. The server stores the passenger, confirmed booking, and seat allocations in one MySQL transaction, generates a PNR, and returns the ticket.
4. Use the PNR lookup section to view the ticket later. Cancellation updates the booking and records the cancellation in MySQL; older payment history, if present, remains untouched.

There is no online payment step. The displayed fare is informational. Existing payment-related tables and records in an upgraded database are left intact and are not used by new bookings.

## Start the application

From the project directory in PowerShell:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-project.ps1
```

The script starts the configured local MySQL service when available and runs the app with `.venv\Scripts\python.exe`. Open `http://127.0.0.1:8000`.

The project `.env` should contain the local MySQL settings (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, and `MYSQL_DATABASE`). Razorpay keys are not needed. The app loads only `MYSQL_` settings from `.env`.

Database initialization is additive: it creates missing tables, adds booking columns when needed, and backfills passenger/seat bridge rows with `INSERT IGNORE`. It does not drop tables or delete existing bookings, passengers, trains, or seats.

## Booking safety and database behavior

- The app locks only the selected seat rows with `SELECT ... FOR UPDATE`, in a consistent ID order, before rechecking availability. Bookings for different seats can proceed concurrently.
- Seat conflicts are checked for overlapping journey segments, so two requests cannot confirm the same seat on the same segment.
- Passenger, booking, and passenger-to-seat rows commit together. An insertion failure rolls the whole transaction back.
- A unique request key makes a repeated submission return the original ticket rather than create duplicate records.
- Confirmed bookings reduce availability immediately. Cancelling a booking releases its seat.
- Existing payment tables are retained for historical data; the app does not read or write them.

## API endpoints

- `GET /api/health` — MySQL connection and database name.
- `GET /api/stations`
- `GET /api/search?from=MS&to=MDU&date=YYYY-MM-DD`
- `POST /api/book` — confirm a booking directly in MySQL and return the ticket.
- `GET /api/booking?pnr=...` or `GET /api/bookings/{pnr}` — retrieve a ticket.
- `POST /api/cancel` or `DELETE /api/bookings/{pnr}` — cancel a confirmed booking.
- `POST /api/race` — demonstrate two concurrent booking requests competing for one seat; temporary demo rows are removed afterward.
- `GET /api/simulations/catalog` — retrieve trains, classes, and seats for the simulator.
- `GET /api/simulations/logs` — retrieve saved transaction and lock activity.
- `POST /api/simulations/acid` — run Atomicity, Consistency, Isolation, or Durability.
- `POST /api/simulations/locks` — run shared, exclusive, independent row-lock, or deadlock examples.
- `POST /api/simulations/reset` — clear only simulator-owned tables and logs.

## ACID and locking lab

The dashboard lets a student choose a real configured train, date, class, seat, and passenger count, then run database demonstrations:

- **Atomicity:** save a staged simulator record or inject a controlled error and verify all stages roll back.
- **Consistency:** validate booking constraints and demonstrate that a unique database key rejects a duplicate seat claim.
- **Isolation:** race two independent MySQL transactions for a simulator-only claim on the same seat; only one can win.
- **Durability:** commit a simulator record and read it back through a fresh database connection.
- **Shared (S) and Exclusive (X) locks:** show compatible readers and a waiting writer using separate MySQL connections.
- **Row locks:** lock two separate seat rows independently.
- **Deadlock:** have two transactions request two rows in reverse order and report InnoDB’s rolled-back victim.

Simulations use separate tables (`acid_simulation_records`, `acid_simulation_claims`, `acid_simulation_logs`, `lock_simulation_logs`, and `transaction_logs`). Lock simulations read and lock existing seat rows. The exclusive-lock example commits a simulator-only seat-status record while holding a real seat-row lock; the waiting transaction reads that committed demo state and the current live booking status. Live seat assignments remain unchanged. Simulation records and activity appear in the dashboard and persist in MySQL. **Reset simulation data** deletes only these simulator-owned rows; it does not delete bookings, passengers, trains, seats, or payment history.

The result dashboard charts commit versus rollback counts, same-seat race outcomes, lock activity counts, and average lock acquisition and wait times from the stored MySQL log durations.

The booking implementation and test suite use the same seat-row locking principle. This prevents duplicate allocation while allowing requests for different seats to proceed concurrently.

### Expected simulator outputs

| Demonstration | Expected result |
|---|---|
| Atomicity success / forced failure | `COMMITTED` with all simulator stages, or `ROLLED_BACK` with no partial stages |
| Consistency | `PASSED`; invalid inputs or duplicate claims are rejected and the before/after state is shown |
| Isolation race | One simulated user commits a seat claim; the other is blocked by the unique seat constraint |
| Durability | `VERIFIED`; displays the simulator booking record ID and reads it using a fresh MySQL connection |
| Shared lock | User A and User B both show `ACQUIRED` for `FOR SHARE` |
| Exclusive lock | User A commits a simulator-only seat status; User B waits, reads it, and sees the real assignment unchanged |
| Row-level locks | Both users acquire locks on different seat rows |
| Deadlock | InnoDB reports a `DEADLOCK_VICTIM`; the other transaction releases its locks |

## Verify saved bookings in MySQL Workbench

```sql
USE railway_booking;

SELECT booking_id, pnr, status, coach_class, fare, created_at, confirmed_at
FROM bookings
ORDER BY booking_id DESC;

SELECT passenger_id, full_name, gender, phone, booking_id, pnr,
       booking_status, train_no, train_name, journey_date, seat_code,
       from_station, to_station
FROM passenger_booking_details
ORDER BY booking_id DESC;

SELECT b.pnr, b.status, p.full_name, t.train_no, t.name AS train_name,
       r.journey_date, s.seat_code, b.coach_class
FROM bookings b
JOIN passengers p ON p.passenger_id = b.passenger_id
JOIN train_runs r ON r.run_id = b.run_id
JOIN trains t ON t.train_no = r.train_no
JOIN seats s ON s.seat_id = b.seat_id
ORDER BY b.booking_id DESC;
```

## Tests

Run unit tests:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Run the MySQL booking tests against a future local train date. They create uniquely tagged temporary records, verify the API response and MySQL rows, then remove only those test records:

```powershell
$env:RAILWAY_TEST_MYSQL = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Remove-Item Env:RAILWAY_TEST_MYSQL
```

With `RAILWAY_TEST_MYSQL=1`, integration tests verify direct confirmation, PNR/ticket retrieval, seat availability updates, duplicate-seat rejection, idempotent resubmission, booking rollback, all four ACID demonstrations, shared/exclusive/row locks, deadlock detection, and concurrent booking requests for the same and different seats. Tests create uniquely tagged records and clean up only those records.

To view the simulation tables and recent activity in Workbench:

```sql
USE railway_booking;
SHOW TABLES;
SELECT * FROM transaction_logs ORDER BY log_id DESC LIMIT 30;
SELECT * FROM acid_simulation_records ORDER BY record_id DESC LIMIT 30;
SELECT * FROM acid_simulation_logs ORDER BY log_id DESC LIMIT 30;
SELECT * FROM lock_simulation_logs ORDER BY log_id DESC LIMIT 30;
```
