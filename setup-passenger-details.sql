USE railway_booking;

-- Keep existing passenger rows. Add the nullable-data-safe default only when
-- this database has not yet received the passenger gender migration.
SET @passenger_gender_ddl = IF(
    EXISTS (
        SELECT 1
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'passengers'
          AND COLUMN_NAME = 'gender'
    ),
    'SELECT 1',
    'ALTER TABLE passengers ADD COLUMN gender ENUM(''FEMALE'',''MALE'',''OTHER'',''PREFER_NOT_TO_SAY'') NOT NULL DEFAULT ''PREFER_NOT_TO_SAY'' AFTER phone'
);
PREPARE passenger_gender_stmt FROM @passenger_gender_ddl;
EXECUTE passenger_gender_stmt;
DEALLOCATE PREPARE passenger_gender_stmt;

CREATE OR REPLACE VIEW passenger_booking_details AS
SELECT
    p.passenger_id,
    p.full_name,
    p.gender,
    p.phone,
    b.booking_id,
    b.pnr,
    b.status AS booking_status,
    b.coach_class,
    b.fare,
    b.created_at AS booking_created_at,
    t.train_no,
    t.name AS train_name,
    r.journey_date,
    seat.seat_code,
    from_station.name AS from_station,
    to_station.name AS to_station
FROM passengers AS p
JOIN bookings AS b ON b.passenger_id = p.passenger_id
JOIN train_runs AS r ON r.run_id = b.run_id
JOIN trains AS t ON t.train_no = r.train_no
JOIN seats AS seat ON seat.seat_id = b.seat_id
JOIN train_stops AS from_stop
  ON from_stop.train_no = t.train_no AND from_stop.stop_order = b.from_order
JOIN stations AS from_station ON from_station.code = from_stop.station_code
JOIN train_stops AS to_stop
  ON to_stop.train_no = t.train_no AND to_stop.stop_order = b.to_order
JOIN stations AS to_station ON to_station.code = to_stop.station_code;
