-- Run once by the postgres container, when its volume is empty: one database per service.
CREATE DATABASE booking;
CREATE DATABASE payment;
CREATE DATABASE ticketing;
CREATE DATABASE agent;
