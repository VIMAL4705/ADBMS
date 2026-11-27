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
JOIN booking_passengers AS bp ON bp.passenger_id = p.passenger_id
JOIN bookings AS b ON b.booking_id = bp.booking_id
JOIN train_runs AS r ON r.run_id = b.run_id
JOIN trains AS t ON t.train_no = r.train_no
LEFT JOIN booking_seats AS bs ON bs.booking_id = b.booking_id AND bs.passenger_id = p.passenger_id
LEFT JOIN seats AS seat ON seat.seat_id = bs.seat_id
JOIN train_stops AS from_stop
  ON from_stop.train_no = t.train_no AND from_stop.stop_order = b.from_order
JOIN stations AS from_station ON from_station.code = from_stop.station_code
JOIN train_stops AS to_stop
  ON to_stop.train_no = t.train_no AND to_stop.stop_order = b.to_order
JOIN stations AS to_station ON to_station.code = to_stop.station_code;
