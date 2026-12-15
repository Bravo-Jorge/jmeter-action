// A starter k6 API test, commented for people who know JMeter but not k6.
//
// Run it on your machine:   k6 run -e BASE_URL=https://staging.example.internal examples/k6/starter.js
// Run it in CI:             the k6 action passes its `variables` input the same way (see load-test-k6.yml).
//
// JMeter → k6 cheat sheet
//   Test plan (.jmx)              → this file (JavaScript)
//   Thread Group                  → `options` (vus/duration or stages) or `scenarios`
//   ${__P(host)} properties        → __ENV.HOST (passed with -e HOST=...)
//   HTTP Request sampler          → http.get / http.post / ...
//   Sampler name (the label)      → the `name` tag on a request
//   Response Assertion            → check()  (records pass/fail; doesn't fail the request)
//   Constant Timer                → sleep()
//   Transaction Controller        → group()
//   Duration/error limits         → `thresholds` (and the report action's max-p95-ms / max-error-pct)

import http from 'k6/http';
import { check, group, sleep } from 'k6';

// Everything environment-specific comes in through variables, so the same script runs
// against local, staging and prod-like environments.
const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8088';
const THINK_MS = Number(__ENV.THINK_MS || 500);

export const options = {
  // Load shape: ramp up to 10 virtual users, hold, ramp down. Each stage is like one
  // step of a JMeter Ultimate/Stepping Thread Group. The action's `vus` and `duration`
  // inputs replace this with a flat load when they're set.
  stages: [
    { duration: __ENV.RAMP || '10s', target: Number(__ENV.VUS || 10) },
    { duration: __ENV.HOLD || '30s', target: Number(__ENV.VUS || 10) },
    { duration: '5s', target: 0 },
  ],

  // k6's own pass/fail rules. When one fails, k6 exits with code 99. The k6 action
  // reports that in its `thresholds` output and, by default, still lets the report
  // publish; the report action's limits decide the run's verdict.
  thresholds: {
    http_req_failed: ['rate<0.01'],     // under 1% failed requests
    http_req_duration: ['p(95)<800'],   // p95 under 800 ms
    checks: ['rate>0.99'],              // 99% of checks pass
  },
};

// Optional: runs once before the test. Whatever it returns is passed to every
// iteration. Use it to log in once and share a token.
export function setup() {
  // const res = http.post(`${BASE_URL}/api/login`, JSON.stringify({ user: __ENV.API_USER, password: __ENV.API_PASSWORD }),
  //   { headers: { 'Content-Type': 'application/json' }, tags: { name: 'login' } });
  // return { token: res.json('token') };
  return {};
}

// The default function is one iteration of one virtual user, run in a loop
// (like the samplers inside a Thread Group).
export default function (data) {
  const params = {
    headers: {
      Accept: 'application/json',
      // Authorization: `Bearer ${data.token}`,
    },
  };

  // group() is like a Transaction Controller: it groups the requests in k6's summary.
  group('browse', () => {
    // The `name` tag is the label in the report. Always set it on URLs with ids in
    // them (e.g. /users/123), or each id becomes its own row.
    const home = http.get(`${BASE_URL}/`, { ...params, tags: { name: 'GET /' } });
    check(home, {
      'status is 200': (r) => r.status === 200,
      'body is not empty': (r) => r.body && r.body.length > 0,
    });
  });

  // A POST with a JSON body looks like this:
  // const created = http.post(`${BASE_URL}/api/items`, JSON.stringify({ name: `item-${__VU}-${__ITER}` }),
  //   { headers: { ...params.headers, 'Content-Type': 'application/json' }, tags: { name: 'POST /api/items' } });
  // check(created, { 'created': (r) => r.status === 201 });
  // const id = created.json('id');
  // http.get(`${BASE_URL}/api/items/${id}`, { ...params, tags: { name: 'GET /api/items/:id' } });

  // Think time between iterations, like a Constant Timer.
  sleep(THINK_MS / 1000);
}
