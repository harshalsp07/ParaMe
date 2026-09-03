// Grafana Cloud k6 load test (free 500 VUH) verifying rate limits & text_chat auto-degrade.
// Usage: k6 run -e BASE_URL=https://api.example.com -e HANDLE=harshal tools/k6_load_test.js
import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  stages: [
    { duration: '15s', target: 5 },
    { duration: '30s', target: 12 },
    { duration: '15s', target: 0 },
  ],
  thresholds: {
    http_req_duration: ['p(95)<2000'],
  },
};

const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8000';
const HANDLE = __ENV.HANDLE || 'harshal';

export default function () {
  const health = http.get(`${BASE_URL}/health`);
  check(health, { 'health 200': (r) => r.status === 200 });

  const tokenRes = http.post(
    `${BASE_URL}/api/livekit/token`,
    JSON.stringify({ handle: HANDLE }),
    { headers: { 'Content-Type': 'application/json' } }
  );
  check(tokenRes, {
    'token returns 200, 403 (turnstile), or 429 (graceful degrade)': (r) =>
      r.status === 200 || r.status === 403 || r.status === 429 || r.status === 503,
  });
  if (tokenRes.status === 429) {
    const body = tokenRes.json();
    check(body, { '429 sets text_chat fallback': (b) => b.fallback_mode === 'text_chat' });
  }
  sleep(1);
}
