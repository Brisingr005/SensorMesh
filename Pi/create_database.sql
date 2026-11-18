-- Import through phpMyAdmin. Creates two tables with four columns each.
-- Existing tables/readings are preserved. pi_receiver.py checks that any
-- existing tables have exactly this four-column structure before starting.
CREATE DATABASE IF NOT EXISTS sensormesh_midsem;
USE sensormesh_midsem;
SET SESSION time_zone = '+00:00';

-- COM5 ESP32
CREATE TABLE IF NOT EXISTS secure (
    sno INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    `time` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dht VARCHAR(64) NULL,
    flame TINYINT UNSIGNED NULL,
    CHECK (flame IS NULL OR flame IN (0, 1))
);

-- COM7 ESP32
CREATE TABLE IF NOT EXISTS bait (
    sno INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    `time` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dht VARCHAR(64) NULL,
    flame TINYINT UNSIGNED NULL,
    CHECK (flame IS NULL OR flame IN (0, 1))
);

-- dht example: '25.4 C, 60.0 %'; NULL means the DHT reading failed.
-- flame: 1 = detected, 0 = not detected, NULL = unavailable.
-- time is the Pi database receipt time. Set the session timezone to +00:00
-- in the future receiver and when viewing timestamps to display UTC.
SHOW TABLES;
