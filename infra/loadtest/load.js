import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter } from 'k6/metrics';
const backends = new Counter('medbook_backend_requests');
export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || '30s',
  thresholds: { http_req_failed: ['rate<0.01'], http_req_duration: ['p(95)<500'], checks: ['rate>0.99'] },
};
export default function () {
  const res = http.get('http://gateway:8080/hello');
  const backend = res.headers['X-Backend-Server'] || 'unknown';
  backends.add(1, { backend });
  check(res, { 'HTTP 200': r => r.status === 200, 'HAProxy backend': () => backend !== 'unknown' });
  sleep(0.25);
}
