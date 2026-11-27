CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(100) PRIMARY KEY,
    applied_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    email VARCHAR(254) NOT NULL,
    phone VARCHAR(20) NOT NULL DEFAULT '',
    password_hash VARCHAR(255) NOT NULL,
    account_status ENUM('ACTIVE','DISABLED') NOT NULL DEFAULT 'ACTIVE',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_users_email (email),
    KEY idx_users_status_created (account_status, created_at),
    CONSTRAINT chk_users_email CHECK (email LIKE '%_@_%._%')
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS user_sessions (
    session_id CHAR(64) PRIMARY KEY,
    user_id BIGINT UNSIGNED NOT NULL,
    csrf_token CHAR(64) NOT NULL,
    expires_at DATETIME(6) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY idx_user_sessions_expiry (expires_at),
    CONSTRAINT fk_user_sessions_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS stations (
    code VARCHAR(8) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    city VARCHAR(80) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS trains (
    train_no VARCHAR(8) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    origin_code VARCHAR(8) NOT NULL,
    destination_code VARCHAR(8) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    CONSTRAINT fk_trains_origin FOREIGN KEY (origin_code) REFERENCES stations(code),
    CONSTRAINT fk_trains_destination FOREIGN KEY (destination_code) REFERENCES stations(code)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS train_stops (
    train_no VARCHAR(8) NOT NULL,
    stop_order INT NOT NULL,
    station_code VARCHAR(8) NOT NULL,
    km_from_origin INT NOT NULL,
    arrival_time CHAR(5) NULL,
    departure_time CHAR(5) NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (train_no, stop_order),
    UNIQUE KEY uq_train_stop_station (train_no, station_code),
    CONSTRAINT fk_stops_train FOREIGN KEY (train_no) REFERENCES trains(train_no) ON DELETE CASCADE,
    CONSTRAINT fk_stops_station FOREIGN KEY (station_code) REFERENCES stations(code)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS train_runs (
    run_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    train_no VARCHAR(8) NOT NULL,
    journey_date DATE NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_train_run_date (train_no, journey_date),
    CONSTRAINT fk_run_train FOREIGN KEY (train_no) REFERENCES trains(train_no)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS passengers (
    passenger_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(80) NOT NULL,
    phone VARCHAR(20) NOT NULL DEFAULT '',
    gender ENUM('FEMALE', 'MALE', 'OTHER', 'PREFER_NOT_TO_SAY') NOT NULL DEFAULT 'PREFER_NOT_TO_SAY',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS seats (
    seat_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    run_id BIGINT UNSIGNED NOT NULL,
    coach_class VARCHAR(4) NOT NULL,
    seat_code VARCHAR(12) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_run_class_seat (run_id, coach_class, seat_code),
    CONSTRAINT fk_seat_run FOREIGN KEY (run_id) REFERENCES train_runs(run_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bookings (
    booking_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    pnr VARCHAR(16) NULL UNIQUE,
    run_id BIGINT UNSIGNED NOT NULL,
    passenger_id BIGINT UNSIGNED NOT NULL,
    seat_id BIGINT UNSIGNED NOT NULL,
    from_order INT NOT NULL,
    to_order INT NOT NULL,
    coach_class VARCHAR(4) NOT NULL,
    fare DECIMAL(10,2) NOT NULL,
    status ENUM('PENDING_PAYMENT', 'CONFIRMED', 'CANCELLED', 'EXPIRED', 'REFUND_PENDING') NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    cancelled_at DATETIME(6) NULL,
    expires_at DATETIME(6) NULL,
    confirmed_at DATETIME(6) NULL,
    request_key VARCHAR(80) NULL UNIQUE,
    user_id BIGINT UNSIGNED NULL,
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    CONSTRAINT chk_booking_route CHECK (to_order > from_order),
    CONSTRAINT chk_booking_fare CHECK (fare >= 0),
    CONSTRAINT fk_booking_run FOREIGN KEY (run_id) REFERENCES train_runs(run_id),
    CONSTRAINT fk_booking_passenger FOREIGN KEY (passenger_id) REFERENCES passengers(passenger_id),
    CONSTRAINT fk_booking_seat FOREIGN KEY (seat_id) REFERENCES seats(seat_id),
    CONSTRAINT fk_booking_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE SET NULL,
    KEY idx_bookings_seat_run_status (run_id, seat_id, status)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS payments (
    payment_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL,
    payment_type ENUM('PAYMENT', 'REFUND') NOT NULL,
    method VARCHAR(40) NOT NULL,
    amount DECIMAL(10,2) NOT NULL,
    status VARCHAR(20) NOT NULL,
    reference VARCHAR(40) NOT NULL UNIQUE,
    gateway VARCHAR(30) NULL,
    gateway_qr_id VARCHAR(80) NULL UNIQUE,
    gateway_order_id VARCHAR(80) NULL,
    gateway_payment_id VARCHAR(80) NULL,
    qr_image_url VARCHAR(500) NULL,
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    expires_at DATETIME(6) NULL,
    paid_at DATETIME(6) NULL,
    idempotency_key VARCHAR(80) NULL UNIQUE,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    CONSTRAINT chk_payment_amount CHECK (amount >= 0),
    CONSTRAINT fk_payment_booking FOREIGN KEY (booking_id) REFERENCES bookings(booking_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS booking_passengers (
    booking_id BIGINT UNSIGNED NOT NULL,
    passenger_id BIGINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (booking_id, passenger_id),
    CONSTRAINT fk_booking_passengers_booking FOREIGN KEY (booking_id) REFERENCES bookings(booking_id) ON DELETE CASCADE,
    CONSTRAINT fk_booking_passengers_passenger FOREIGN KEY (passenger_id) REFERENCES passengers(passenger_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS booking_seats (
    booking_seat_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL,
    passenger_id BIGINT UNSIGNED NOT NULL,
    seat_id BIGINT UNSIGNED NOT NULL,
    run_id BIGINT UNSIGNED NOT NULL,
    from_order INT NOT NULL,
    to_order INT NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_booking_passenger_seat (booking_id, passenger_id),
    KEY idx_booking_seat_conflicts (run_id, seat_id, from_order, to_order),
    CONSTRAINT chk_booking_seat_route CHECK (to_order > from_order),
    CONSTRAINT fk_booking_seat_booking FOREIGN KEY (booking_id) REFERENCES bookings(booking_id) ON DELETE CASCADE,
    CONSTRAINT fk_booking_seat_passenger FOREIGN KEY (passenger_id) REFERENCES passengers(passenger_id),
    CONSTRAINT fk_booking_seat_seat FOREIGN KEY (seat_id) REFERENCES seats(seat_id),
    CONSTRAINT fk_booking_seat_run FOREIGN KEY (run_id) REFERENCES train_runs(run_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS payment_transactions (
    transaction_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    payment_id BIGINT UNSIGNED NOT NULL,
    booking_id BIGINT UNSIGNED NOT NULL,
    gateway VARCHAR(30) NOT NULL,
    gateway_payment_id VARCHAR(80) NOT NULL UNIQUE,
    gateway_order_id VARCHAR(80) NULL,
    amount DECIMAL(10,2) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    method VARCHAR(30) NULL,
    status VARCHAR(30) NOT NULL,
    paid_at DATETIME(6) NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    CONSTRAINT fk_payment_transaction_payment FOREIGN KEY (payment_id) REFERENCES payments(payment_id),
    CONSTRAINT fk_payment_transaction_booking FOREIGN KEY (booking_id) REFERENCES bookings(booking_id),
    KEY idx_payment_transaction_booking (booking_id, status)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS refunds (
    refund_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    transaction_id BIGINT UNSIGNED NOT NULL UNIQUE,
    gateway_refund_id VARCHAR(80) NULL UNIQUE,
    idempotency_key VARCHAR(80) NOT NULL UNIQUE,
    amount DECIMAL(10,2) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    reason VARCHAR(200) NOT NULL,
    status VARCHAR(30) NOT NULL,
    requested_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    processed_at DATETIME(6) NULL,
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    CONSTRAINT fk_refund_transaction FOREIGN KEY (transaction_id) REFERENCES payment_transactions(transaction_id),
    KEY idx_refund_status (status, requested_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS payment_webhook_events (
    webhook_event_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    gateway VARCHAR(30) NOT NULL,
    event_id VARCHAR(120) NOT NULL,
    event_type VARCHAR(100) NOT NULL,
    body_sha256 CHAR(64) NOT NULL,
    processing_status ENUM('RECEIVED', 'PROCESSED', 'IGNORED', 'FAILED') NOT NULL DEFAULT 'RECEIVED',
    received_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    processed_at DATETIME(6) NULL,
    UNIQUE KEY uq_gateway_event (gateway, event_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS cancellations (
    cancellation_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    booking_id BIGINT UNSIGNED NOT NULL UNIQUE,
    reason VARCHAR(160) NOT NULL,
    refund_amount DECIMAL(10,2) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    CONSTRAINT fk_cancellation_booking FOREIGN KEY (booking_id) REFERENCES bookings(booking_id)
) ENGINE=InnoDB;

-- ACID/locking simulator data is isolated from passenger and booking records.
CREATE TABLE IF NOT EXISTS transaction_logs (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    transaction_id CHAR(36) NOT NULL,
    user_label VARCHAR(40) NOT NULL,
    operation VARCHAR(100) NOT NULL,
    lock_type VARCHAR(24) NOT NULL DEFAULT 'NONE',
    record_ref VARCHAR(100) NULL,
    status VARCHAR(24) NOT NULL,
    result VARCHAR(500) NOT NULL,
    duration_ms INT UNSIGNED NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY idx_transaction_log_created (created_at),
    KEY idx_transaction_log_status (status, created_at),
    KEY idx_transaction_log_type (lock_type, status)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS acid_simulation_logs (
    acid_log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    transaction_id CHAR(36) NOT NULL,
    property VARCHAR(20) NOT NULL,
    operation VARCHAR(100) NOT NULL,
    status VARCHAR(24) NOT NULL,
    before_state JSON NOT NULL,
    after_state JSON NOT NULL,
    result VARCHAR(1000) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY idx_acid_log_property_created (property, created_at),
    KEY idx_acid_log_transaction (transaction_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS lock_simulation_logs (
    lock_log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    simulation_id CHAR(36) NOT NULL,
    transaction_id CHAR(36) NOT NULL,
    user_label VARCHAR(40) NOT NULL,
    lock_type VARCHAR(24) NOT NULL,
    record_ref VARCHAR(100) NOT NULL,
    status VARCHAR(24) NOT NULL,
    wait_ms INT UNSIGNED NULL,
    result VARCHAR(500) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY idx_lock_log_simulation (simulation_id, created_at),
    KEY idx_lock_log_type_status (lock_type, status, created_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS acid_simulation_records (
    record_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    transaction_id CHAR(36) NOT NULL,
    stage VARCHAR(32) NOT NULL,
    train_no VARCHAR(8) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci NOT NULL,
    journey_date DATE NOT NULL,
    run_id BIGINT UNSIGNED NOT NULL,
    seat_id BIGINT UNSIGNED NOT NULL,
    coach_class VARCHAR(4) NOT NULL,
    seat_code VARCHAR(12) NOT NULL,
    description VARCHAR(160) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_acid_sim_transaction_stage (transaction_id, stage),
    KEY idx_acid_sim_record_created (created_at),
    CONSTRAINT fk_acid_sim_record_train FOREIGN KEY (train_no) REFERENCES trains(train_no),
    CONSTRAINT fk_acid_sim_record_run FOREIGN KEY (run_id) REFERENCES train_runs(run_id),
    CONSTRAINT fk_acid_sim_record_seat FOREIGN KEY (seat_id) REFERENCES seats(seat_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS acid_simulation_claims (
    claim_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    transaction_id CHAR(36) NOT NULL,
    user_label VARCHAR(40) NOT NULL,
    run_id BIGINT UNSIGNED NOT NULL,
    seat_id BIGINT UNSIGNED NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE KEY uq_acid_sim_claim_seat (run_id, seat_id),
    KEY idx_acid_sim_claim_transaction (transaction_id),
    CONSTRAINT fk_acid_sim_claim_run FOREIGN KEY (run_id) REFERENCES train_runs(run_id) ON DELETE CASCADE,
    CONSTRAINT fk_acid_sim_claim_seat FOREIGN KEY (seat_id) REFERENCES seats(seat_id) ON DELETE CASCADE
) ENGINE=InnoDB;
