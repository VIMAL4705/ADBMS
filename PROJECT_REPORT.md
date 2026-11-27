# Micro Project 06

## Design of Railway Booking Database and Transaction Management System

**Student name:** ______________________________  
**Register number:** ___________________________  
**Department / course:** _______________________  
**Institution:** _______________________________  
**Academic year:** _____________________________

**Integrated course outcomes:** CO1, CO2, CO3

---

## Abstract

The Railway Booking Database and Transaction Management System is a local web application for searching Tamil Nadu train services and creating railway bookings. A passenger selects a route, date, train, travel class, passenger details, and seat. The Python backend validates the request and saves the confirmed booking, passengers, and seat assignments to MySQL in a single transaction. A PNR is generated and the ticket can be viewed immediately or retrieved later using the booking lookup form.

The project demonstrates relational database design, foreign-key relationships, transaction processing, rollback, request idempotency, and protection against assigning an already-booked seat. An interactive lab also demonstrates ACID properties and MySQL shared, exclusive, row-level, and deadlock behavior using real InnoDB transactions. The project uses coursework schedule, fare, distance, and seat-inventory data; it is not connected to IRCTC or a live railway reservation service. Online payment and UPI QR functionality have been removed. Existing payment-history tables in an upgraded database are preserved but are not used for new bookings.

## 1. Introduction

Online railway reservation systems must coordinate train schedules, passengers, routes, and seat availability. If two users request the same seat at nearly the same time, the system must allow only one booking. Passenger and seat data must also remain consistent if part of a booking operation fails.

This project provides a small, local example of those problems. The browser presents the booking interface, Python handles requests and database transactions, and MySQL stores the persistent railway and booking records.

## 2. Problem Statement

Design a railway booking system that stores railway and passenger data in a relational database, supports train search and ticket lookup, and protects seat allocations during concurrent requests. A booking must either save all related records successfully or roll them all back if an insertion fails.

## 3. Objectives

- Store stations, trains, routes, schedules, seats, passengers, bookings, and cancellations in MySQL.
- Search for trains by boarding station, destination, and journey date.
- Collect passenger name, phone, gender, travel class, and seat selection.
- Confirm a booking directly in the database and issue a PNR without an online payment step.
- Prevent duplicate seat allocation, including overlapping route segments.
- Use database transactions to keep passenger, booking, and seat records consistent.
- Display and retrieve tickets using the PNR.
- Demonstrate failure rollback and concurrent seat protection.
- Demonstrate Atomicity, Consistency, Isolation, and Durability with separate MySQL simulator records.
- Observe shared/exclusive locks, independent row locks, lock waits, and InnoDB deadlock handling.

## 4. Project Scope and Features

The configured dataset includes Tamil Nadu stations such as Chennai Egmore, Tambaram, Tiruchchirappalli Jn, and Madurai Jn. Example services include 12635 Vaigai Superfast Express, 12637 Pandian Superfast Express, 12653 Rockfort Express, 22675 Chozhan Superfast Express, and 12673 Cheran Superfast Express.

### Passenger features

- Select stations and journey date.
- Search configured train services and view classes, indicative fares, and availability.
- Choose one or more passengers, enter passenger details, and select or auto-assign seats.
- Confirm the booking and receive a PNR and ticket.
- Look up a ticket by PNR, print it, or cancel a confirmed booking.

### Database and transaction features

- Persistent MySQL records for trains, runs, seats, passengers, bookings, and cancellations.
- Atomic writes for booking and seat allocation.
- Row locks on the selected seats during booking, instead of serializing every booking for a train run.
- Route-segment conflict checks to prevent overlapping bookings for the same seat.
- Unique request keys so a repeated submission returns the existing ticket instead of duplicating a booking.
- Automatic rollback if a database write fails.
- A browser-based ACID/locking dashboard with persisted simulator logs and a reset limited to simulator tables.
- A real booking concurrency demonstration: same-seat requests yield one winner; different seats can commit concurrently.

## 5. Technologies and Tools Used

| Area | Technology |
|---|---|
| Frontend structure | HTML5 |
| Frontend styling | CSS3 |
| Frontend behavior | JavaScript |
| Backend | Python 3 with the standard-library `http.server` module |
| Database | MySQL Server 8, database `railway_booking` |
| Python database driver | `mysql-connector-python` |
| Environment configuration | `python-dotenv`; the application loads MySQL settings from the project `.env` file |
| Development environment | Visual Studio Code |
| Database administration | MySQL Workbench |
| Local startup | PowerShell scripts and the project `.venv` Python environment |

The project does not require a Razorpay SDK or online payment credentials. Python dependencies are listed in `requirements.txt`.

## 6. System Architecture

```mermaid
flowchart LR
    Browser[Browser UI<br/>HTML, CSS, JavaScript] -->|JSON HTTP requests| Server[Python HTTP server<br/>app.py]
    Server -->|Parameterized SQL<br/>transactions| DB[(MySQL<br/>railway_booking)]
    Server -->|ACID and lock simulations| Lab[(Simulator-only tables)]
    DB -->|Booking, passenger,<br/>seat, and ticket data| Server
    Server -->|JSON responses| Browser
```

The frontend sends JSON requests to the Python server. The backend validates the request, performs SQL operations through `mysql-connector-python`, and returns JSON containing search results, booking details, tickets, or simulator results. The browser renders those results while retaining the existing visual layout and styling. Simulation writes use dedicated simulator tables and never create or alter actual passenger bookings.

## 7. Database Design

The active booking flow uses the following tables and view:

| Table / view | Purpose |
|---|---|
| `stations` | Station code, name, and city |
| `trains` | Train number, name, origin, and destination |
| `train_stops` | Ordered stations and route distances/times for each train |
| `train_runs` | A train scheduled for a particular journey date |
| `seats` | Seats available for a run and travel class |
| `passengers` | Passenger name, phone, gender, and timestamps |
| `bookings` | PNR, train run, primary passenger/seat, route segment, class, fare, status, and request key |
| `booking_passengers` | Passengers included in a booking, including group bookings |
| `booking_seats` | Seat allocation for each passenger and route segment |
| `cancellations` | Cancellation audit record |
| `schema_migrations` | Applied additive schema upgrades |
| `passenger_booking_details` | Read-only view joining passenger, booking, train, station, date, and seat details |
| `transaction_logs` | Persisted transaction and lock events displayed by the dashboard |
| `acid_simulation_logs` | Outcomes for ACID demonstrations |
| `lock_simulation_logs` | Outcomes for lock demonstrations |
| `acid_simulation_records` | Committed, simulation-only staged records for Atomicity and Durability |
| `acid_simulation_claims` | Temporary unique claims used to demonstrate isolation; cleared after each race |

Primary keys identify records. Foreign keys connect runs to trains, seats to runs, bookings to passengers/runs/seats, and group passenger/seat rows to their booking. Unique keys protect train-run dates, seats within a run/class, PNRs, and booking request keys.

Existing payment-related tables from earlier project versions are not dropped. They are retained for historical data and are not used by the current booking application.

## 8. Booking Transaction

When a passenger submits the booking form, the backend:

1. Validates passenger details, journey date, route, class, and seat selections.
2. Starts a MySQL transaction at `READ COMMITTED` isolation.
3. Creates or finds the train run, checks availability, and locks the selected seat rows with `SELECT ... FOR UPDATE` in a consistent order.
4. Rechecks availability after the lock and rejects requested seats that became unavailable or overlap a booked route segment.
5. Inserts passenger records and generates a unique PNR.
6. Inserts a `CONFIRMED` booking and its passenger and seat bridge rows.
7. Commits all records together and retrieves the ticket for display.

If any database operation fails, the backend rolls back the transaction. Passenger, booking, and seat rows from that incomplete request are therefore not left partially saved. If the same request key is submitted again, the server returns the existing ticket.

### ACID and Lock Simulation Lab

The page includes controls for Atomicity, Consistency, Isolation, and Durability plus shared (S), exclusive (X), row-level, and deadlock demonstrations. The backend opens real independent MySQL connections and runs InnoDB transactions. Atomicity can intentionally fail between stages to show rollback; Consistency validates the request and uses a unique key to reject duplicate seat claims; Isolation races two transactions for one simulator-only claim; and Durability verifies a committed record through a new connection. In the exclusive-lock example, User A commits a simulator-only seat status while holding the real seat-row lock; User B waits, then reads that committed demo status and the unchanged live assignment. The dashboard loads transaction totals and timing data from MySQL and charts commit/rollback counts, same-seat race results, lock activity, and average acquisition/wait times. The reset button deletes only rows in simulator-owned tables. Simulations do not alter actual passenger bookings.

## 9. Main API Endpoints

| Method and endpoint | Purpose |
|---|---|
| `GET /api/health` | Check MySQL availability and report the database name |
| `GET /api/stations` | Retrieve stations for the search form |
| `GET /api/search?from=MS&to=MDU&date=YYYY-MM-DD` | Search train services and current seat availability |
| `POST /api/book` | Save a confirmed booking and return its ticket |
| `GET /api/booking?pnr=...` | Retrieve a ticket by PNR |
| `GET /api/bookings/{pnr}` | Alternate ticket lookup route |
| `POST /api/cancel` | Cancel a confirmed booking and record the cancellation |
| `DELETE /api/bookings/{pnr}` | Alternate cancellation route |
| `POST /api/race` | Run the shared-seat concurrency demonstration |
| `GET /api/simulations/catalog` | Read trains, classes, and seats for the simulator |
| `GET /api/simulations/logs` | Read persisted transaction and lock logs and summary counts |
| `POST /api/simulations/acid` | Run Atomicity, Consistency, Isolation, or Durability |
| `POST /api/simulations/locks` | Run shared, exclusive, row-level, or deadlock simulation |
| `POST /api/simulations/reset` | Clear simulator-owned tables only |

## 10. User Workflow

1. Start MySQL and run the website.
2. Choose a boarding station, destination, and date.
3. Search trains and select a service.
4. Select the travel class and number of passengers.
5. Enter each passenger’s name, optional phone, and gender; select a seat or leave it for automatic assignment.
6. Select **Confirm booking**.
7. View the confirmed PNR and ticket. The PNR can also be entered in **Manage a booking** to retrieve the ticket later.

### Expected Simulator Results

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

## 11. Testing and Results

The implementation was checked against the local MySQL database on 27 November 2026.

| Test | Result |
|---|---|
| Python source compilation | Passed |
| JavaScript syntax check | Passed |
| Passenger validation rejects duplicate seat selections in one group | Passed |
| Complete booking through `POST /api/book` | Passed; HTTP 200 and a confirmed PNR returned |
| MySQL retrieval of booking, passenger, train/date, and seat | Passed |
| Passenger details view contains the new booking | Passed |
| New booking has no payment row | Passed |
| Repeated request key returns the same PNR | Passed |
| Ticket lookup by PNR | Passed; HTTP 200 and ticket data returned |
| Seat availability refresh after booking | Passed; booked seat no longer appears |
| Attempt to book the same seat again | Passed; HTTP 409 conflict returned |
| Forced failure during seat-row insertion | Passed; transaction rollback left no booking or passenger record |
| Live homepage and MySQL health endpoint | Passed; homepage HTTP 200, database `railway_booking`, integrity check `1` |
| Removed payment/admin routes | Passed; those routes return HTTP 404 |
| Additive MySQL initialization | Passed; five simulator tables were created. Existing counts still match the pre-change backup: 18 bookings, 18 passengers, 7 train runs, and 168 seats |
| Atomicity and rollback | Passed; staged records committed together, and an injected failure rolled back all stages |
| Consistency and isolation | Passed; validation rejected a duplicate claim, and only one of two concurrent simulation claims committed |
| Durability | Passed; a committed simulator record was read back through a new database connection |
| Shared, exclusive, and independent row locks | Passed; shared locks coexisted, an exclusive request waited, and different seat rows were independent |
| Deadlock handling | Passed; InnoDB detected a two-row deadlock and rolled back a victim transaction |
| Real booking concurrency | Passed; same-seat requests had one winner and different-seat requests both committed |
| HTTP endpoints and website page | Passed; MySQL health, catalog, ACID, lock, logs, and homepage requests returned HTTP 200 |
| Complete MySQL integration suite | Passed; 15 tests, 0 failures, 0 errors |

Database integration tests create uniquely identified temporary records and remove only those test records. Existing railway and booking records are not deleted by the tests.

A compressed database backup was created before initialization at `data/backups/railway_booking-source-20261127T024842560761Z.sql.gz`. After tests, the five simulator tables contain no leftover test rows.

## 12. Setup and Run Instructions

From the project folder in PowerShell:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-project.ps1
```

Open `http://127.0.0.1:8000` in a browser. The `.env` file must contain the MySQL connection values for `localhost:3306` and `railway_booking`. The database password remains local and is not included in this report. Install project dependencies with:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Run the normal test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Run the MySQL integration tests:

```powershell
$env:RAILWAY_TEST_MYSQL = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Remove-Item Env:RAILWAY_TEST_MYSQL
```

## 13. MySQL Verification Queries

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

SELECT transaction_id, user_label, operation, lock_type, record_ref, status, result, created_at
FROM transaction_logs
ORDER BY log_id DESC
LIMIT 30;

SELECT * FROM acid_simulation_records ORDER BY record_id DESC LIMIT 30;
SELECT * FROM acid_simulation_logs ORDER BY log_id DESC LIMIT 30;
SELECT * FROM lock_simulation_logs ORDER BY log_id DESC LIMIT 30;
```

The simulator uses these additional InnoDB tables: `transaction_logs`, `acid_simulation_logs`, `lock_simulation_logs`, `acid_simulation_records`, and `acid_simulation_claims`. All demo activity is separate from the real booking tables. The Reset button clears only these five simulator tables.

## 14. Scope and Limitations

- The application is a coursework prototype and is not an official Indian Railways or IRCTC service.
- Train names and numbers are based on real services, while route timings, distances, fares, and inventory are project data.
- The fare is informational. The application does not collect payments or issue real railway reservations.
- The current cancellation operation records a cancellation in MySQL; it does not contact a payment provider.
- The app is configured for local development on the user’s computer and is not deployed for public use.

## 15. Conclusion

The project demonstrates how a railway booking workflow can use a relational MySQL database and ACID transactions to protect passenger and seat data. A confirmed ticket is created only when its passenger, booking, and seat records can be saved together. The simulator adds repeatable, visible demonstrations of rollback, constraints, isolation, durability, S/X/row locks, and deadlock recovery. Booking concurrency is protected by per-seat row locks, and the verified MySQL test suite confirms same-seat exclusion and independent-seat concurrency. Train search, ticket lookup, cancellation history, and simulator logging are implemented while preserving the existing website design and historical database records.
