// Flash sale: buyers race for the seats of one flight.
//
// Each iteration is one buyer: look at the seat map, hold a random free seat, book it, then wait
// for the saga to confirm it. Buyers arrive at a fixed rate whether or not the server keeps up
// (an open model), so a slow server shows up as latency instead of as fewer requests.
//
// Pass/fail (exit code): no seat sold twice (one threshold per seat), under 1% unexpected errors,
// p99 latency per step under P99_MS. The summary also compares seats sold with the database.
// Run with PAYMENT_DECLINE_RATE and TICKETING_FAILURE_RATE at 0, so every booking can confirm.
//
//   k6 run loadtest/flash-sale.js
//   k6 run -e BASE_URL=http://127.0.0.1:8000 -e PEAK_RATE=200 -e DURATION=60s loadtest/flash-sale.js

import http from 'k6/http';
import exec from 'k6/execution';
import { check, fail, sleep } from 'k6';
import { Counter, Gauge, Trend } from 'k6/metrics';
import { textSummary } from 'https://jslib.k6.io/k6-summary/0.1.0/index.js';

const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8000';
const ROUTE = (__ENV.ROUTE || 'BLR-GOI').split('-');
// Tomorrow: always inside the 14 days of flights the booking service creates at startup.
const DATE = __ENV.DATE || new Date(Date.now() + 24 * 3600 * 1000).toISOString().slice(0, 10);
const PEAK_RATE = Number(__ENV.PEAK_RATE || 100); // buyers arriving per second
const DURATION = __ENV.DURATION || '60s'; // time spent at the peak rate
const P99_MS = Number(__ENV.P99_MS || 500);
const SAGA_P99_MS = Number(__ENV.SAGA_P99_MS || 3000);

const SEATS = [];
for (let row = 1; row <= 30; row++) {
  for (const letter of 'ABCDEF') SEATS.push(`${row}${letter}`);
}

const seatsSold = new Counter('seats_sold');
const holdConflicts = new Counter('hold_conflicts');
const soldOut = new Counter('sold_out');
const sagaDuration = new Trend('saga_duration', true);
const seatsInDatabase = new Gauge('seats_booked_in_database');

// A 409 (someone else got the seat) is a normal answer in a flash sale, not an error.
http.setResponseCallback(http.expectedStatuses(200, 201, 409));

export const options = {
  scenarios: {
    flash_sale: {
      executor: 'ramping-arrival-rate',
      startRate: Math.max(1, Math.round(PEAK_RATE / 10)),
      timeUnit: '1s',
      preAllocatedVUs: PEAK_RATE,
      maxVUs: PEAK_RATE * 10,
      stages: [
        { target: PEAK_RATE, duration: '10s' },
        { target: PEAK_RATE, duration: DURATION },
      ],
    },
  },
  thresholds: {
    // The proof: every seat appears in at most one successful booking response.
    ...Object.fromEntries(SEATS.map((seat) => [`seats_sold{seat:${seat}}`, ['count<=1']])),
    http_req_failed: ['rate<0.01'],
    checks: ['rate>0.99'],
    'http_req_duration{name:seat_map}': [`p(99)<${P99_MS}`],
    'http_req_duration{name:hold}': [`p(99)<${P99_MS}`],
    'http_req_duration{name:book}': [`p(99)<${P99_MS}`],
    saga_duration: [`p(99)<${SAGA_P99_MS}`],
  },
  summaryTrendStats: ['med', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  const [origin, destination] = ROUTE;
  const search = http.get(
    `${BASE_URL}/flights?origin=${origin}&destination=${destination}&date=${DATE}`,
    { tags: { name: 'setup' } },
  );
  if (search.status !== 200 || search.json().length === 0) {
    fail(`no ${origin}-${destination} flights on ${DATE} at ${BASE_URL} (HTTP ${search.status})`);
  }
  const flight = search.json().sort((a, b) => b.seats_left - a.seats_left)[0];
  return {
    flightId: flight.flight_id,
    bookedBefore: bookedSeats(flight.flight_id, 'setup'),
    run: Date.now().toString(36), // keeps Idempotency-Keys unique across runs
  };
}

export default function (data) {
  const free = seatMap(data.flightId, 'seat_map').filter((seat) => seat.status === 'free');
  if (free.length === 0) {
    soldOut.add(1);
    return;
  }
  const seat = free[Math.floor(Math.random() * free.length)].seat_no;
  const key = `${data.run}-${exec.scenario.iterationInTest}`;

  const hold = post('/holds', { flight_id: data.flightId, seats: [seat] }, `hold-${key}`, 'hold');
  check(hold, { 'hold: 201 or 409': (r) => r.status === 201 || r.status === 409 });
  if (hold.status !== 201) {
    holdConflicts.add(1);
    return;
  }

  const body = { hold_id: hold.json('hold_id'), passenger_name: `Buyer ${key}` };
  const booking = post('/bookings', body, `book-${key}`, 'book');
  if (!check(booking, { 'book: 201': (r) => r.status === 201 })) return;
  for (const sold of booking.json('seats')) seatsSold.add(1, { seat: sold });
  waitForSaga(booking.json('booking_id'));
}

export function teardown(data) {
  seatsInDatabase.add(bookedSeats(data.flightId, 'teardown') - data.bookedBefore);
}

export function handleSummary(data) {
  const report = markdownReport(data);
  for (const name of Object.keys(data.metrics)) {
    if (name.startsWith('seats_sold{')) delete data.metrics[name]; // 180 lines, already in report
  }
  const outputs = { stdout: `${textSummary(data, { indent: ' ', enableColors: true })}\n\n${report}\n` };
  if (__ENV.SUMMARY_FILE) outputs[__ENV.SUMMARY_FILE] = `${report}\n`;
  return outputs;
}

function seatMap(flightId, name) {
  const response = http.get(`${BASE_URL}/flights/${flightId}/seats`, { tags: { name } });
  return response.status === 200 ? response.json('seats') : [];
}

function bookedSeats(flightId, name) {
  return seatMap(flightId, name).filter((seat) => seat.status === 'booked').length;
}

function post(path, body, idempotencyKey, name) {
  return http.post(`${BASE_URL}${path}`, JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
    tags: { name },
  });
}

function waitForSaga(bookingId) {
  const started = Date.now();
  // Poll like a browser would (every 0.5 s); faster polling becomes the load itself.
  for (let attempt = 0; attempt < 60; attempt++) {
    const status = http
      .get(`${BASE_URL}/bookings/${bookingId}`, { tags: { name: 'booking_status' } })
      .json('status');
    if (status === 'CONFIRMED' || status === 'CANCELLED') {
      sagaDuration.add(Date.now() - started);
      check(status, { 'saga: confirmed': (s) => s === 'CONFIRMED' });
      return;
    }
    sleep(0.5);
  }
  check(bookingId, { 'saga: finished within 30 s': () => false });
}

function markdownReport(data) {
  const metrics = data.metrics;
  const count = (name) => (metrics[name] ? metrics[name].values.count : 0);
  const latency = (name) => {
    const values = metrics[name] && metrics[name].values;
    return values ? `${Math.round(values['p(95)'])} ms / ${Math.round(values['p(99)'])} ms` : 'n/a';
  };
  const sold = count('seats_sold');
  const inDatabase = metrics.seats_booked_in_database
    ? metrics.seats_booked_in_database.values.value
    : 'unknown';
  const soldTwice = SEATS.filter((seat) => {
    const metric = metrics[`seats_sold{seat:${seat}}`];
    return metric && metric.thresholds && !metric.thresholds['count<=1'].ok;
  });
  const failed = Object.entries(metrics).flatMap(([name, metric]) =>
    Object.entries(metric.thresholds || {})
      .filter(([, result]) => !result.ok)
      .map(([expression]) => `${name} ${expression}`),
  );
  const flight = (data.setup_data && data.setup_data.flightId) || '?';
  const errorRate = metrics.http_req_failed ? metrics.http_req_failed.values.rate : 0;
  const rows = [
    ['Flight', `${flight} (${ROUTE.join('-')}, ${DATE})`],
    ['Load', `${PEAK_RATE} buyers/s for ${DURATION}, after a 10 s ramp-up`],
    ['Buyers started', count('iterations')],
    ['Buyers the load generator could not start', count('dropped_iterations')],
    ['Seats sold (201 responses)', sold],
    ['Seats booked in the database', inDatabase],
    ['Database agrees with responses', inDatabase === sold ? 'yes' : 'NO'],
    ['Seats sold twice', soldTwice.length === 0 ? 'none' : soldTwice.join(', ')],
    ['Lost the race for a seat (409)', count('hold_conflicts')],
    ['Arrived after the sell-out', count('sold_out')],
    ['Unexpected HTTP errors', `${(errorRate * 100).toFixed(2)}%`],
    ['Seat map p95 / p99', latency('http_req_duration{name:seat_map}')],
    ['Hold p95 / p99', latency('http_req_duration{name:hold}')],
    ['Book p95 / p99', latency('http_req_duration{name:book}')],
    ['Booked to confirmed (saga) p95 / p99', latency('saga_duration')],
    ['Thresholds', failed.length === 0 ? 'all passed' : `FAILED: ${failed.join('; ')}`],
  ];
  const table = rows.map(([label, value]) => `| ${label} | ${value} |`);
  return ['## Flash-sale load test', '', '| | |', '|---|---|', ...table].join('\n');
}
