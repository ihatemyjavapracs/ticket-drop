// k6 load test. Every fan behaves a little badly, like real people do.
//   k6 run -e API=http://127.0.0.1:9000 -e STATUS=http://127.0.0.1:9000/status.json -e FANS=1000 load/drop.js
import http from 'k6/http';
import { sha256 } from 'k6/crypto';
import { sleep } from 'k6';
import { Counter } from 'k6/metrics';

const API = __ENV.API, STATUS = __ENV.STATUS, FANS = Number(__ENV.FANS || 1000);
const RUN = __ENV.RUN || String(Date.now());   // k6 calls this per fan, which is fine
const bought = new Counter('fans_with_ticket');
const soldOut = new Counter('fans_sold_out');
const gaveUp = new Counter('fans_gave_up');
const refunded = new Counter('late_payments_refunded');
const serverErrors = new Counter('server_errors');
const twoAnswers = new Counter('double_click_got_two_answers');

export const options = {
  scenarios: { fans: { executor: 'per-vu-iterations', vus: FANS, iterations: 1, maxDuration: '15m' } },
  thresholds: { server_errors: ['count==0'], double_click_got_two_answers: ['count==0'] },
};

export default function () {
  const secret = sha256(`${RUN}-${__VU}-${Math.random()}`, 'hex');
  const headers = { 'x-fan-secret': secret, 'content-type': 'application/json' };
  const seen = (r) => { if (r.status >= 500 && r.status !== 503) serverErrors.add(1); return r; };
  const post = (path, data) => ['POST', API + path, JSON.stringify(data || {}), { headers }];
  // Two identical requests at the same moment: a double click.
  const twice = (path, data) => http.batch([post(path, data), post(path, data)]).map(seen);

  // One in five arrives just after the sale starts, the rest together before it.
  const late = __VU % 5 === 0;
  if (late) while (seen(http.get(STATUS)).json('state') === 'open') sleep(1);
  const join = JSON.stringify({ fan: sha256(secret, 'hex') });
  seen(http.post(`${API}/join`, join, { headers }));
  if (__VU % 7 === 0) seen(http.post(`${API}/join`, join, { headers }));

  const habit = Math.random();
  let misbehaved = false, number = null, serving = 0;
  for (;;) {
    // Like the website: check often near the front, less often further back.
    const ahead = number === null ? 0 : number - serving;
    sleep((ahead > 100 ? 8 : 3) + Math.random() * 3);
    const status = seen(http.get(STATUS)).json();
    serving = status.serving;
    // Wait on the cheap public file. Only ask the API once it is our turn.
    if (number !== null && status.serving < number && status.state !== 'closed') continue;
    if (number === null && (status.state === 'open' || status.state === 'drawing')) continue;
    const me = seen(http.get(`${API}/me`, { headers }));
    if (me.status !== 200) continue;
    const { state } = me.json();
    number = me.json('number') || null;
    if (state === 'bought') { bought.add(1); return; }
    if (status.state === 'closed' && state !== 'in' && state !== 'holding') { soldOut.add(1); return; }
    if (state === 'lapsed') { seen(http.post(`${API}/requeue`, '{}', { headers })); number = null; continue; }
    if (state !== 'in') continue;

    if (!misbehaved && habit < 0.05) { misbehaved = true; sleep(18); continue; }   // misses the turn
    const [a, b] = twice('/hold');
    const held = [a, b].filter((r) => r.status === 200).map((r) => r.json());
    if (held.length === 2 && held[0].hold_id !== held[1].hold_id) twoAnswers.add(1);
    if (!held.length) continue;
    const hold_id = held[0].hold_id;
    if (!misbehaved && habit < 0.08) { gaveUp.add(1); return; }                    // walks away
    if (!misbehaved && habit < 0.13) { misbehaved = true; sleep(22); }             // pays too late
    else sleep(1 + Math.random() * 3);
    if (habit > 0.85) seen(http.post(...post('/pay', { hold_id, test_result: 'decline' }).slice(1)));

    const paid = twice('/pay', { hold_id, test_result: 'approve' }).filter((r) => r.status === 200).map((r) => r.json());
    if (paid.length === 2 && paid[0].ticket !== paid[1].ticket) twoAnswers.add(1);
    if (paid.length && paid[0].state === 'refunded') { refunded.add(1); number = null; }
  }
}
