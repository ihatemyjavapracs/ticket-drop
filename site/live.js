// Talks to the real backend. demo.js offers the same four functions with sample data.
import { API_URL, STATUS_URL } from './config.js';

async function readFile(url) {
  const r = await fetch(url, { cache: 'no-store' });
  if (r.status === 403 || r.status === 404) return null;   // S3 says this when there is no file yet
  if (!r.ok) throw new Error(`status ${r.status}`);
  return r.json();
}

export const status = () => readFile(STATUS_URL);
export const draw = () => readFile(STATUS_URL.replace('status.json', 'draw.json'));

export async function join(fan) {
  const r = await fetch(`${API_URL}/join`, {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ fan }),
  });
  if (!r.ok) throw new Error(`join ${r.status}`);
}

export async function api(route, { secret, staffKey, body } = {}) {
  const [method, path] = route.split(' ');
  const headers = {};
  if (secret) headers['x-fan-secret'] = secret;
  if (staffKey) headers['x-staff-key'] = staffKey;
  if (body) headers['content-type'] = 'application/json';
  // Busy (503) and too fast (429) mean "try again". Every request here is safe to repeat.
  for (let attempt = 0; ; attempt++) {
    const r = await fetch(API_URL + path, { method, headers, cache: 'no-store', body: body && JSON.stringify(body) });
    if ((r.status === 503 || r.status === 429) && attempt < 4) {
      await new Promise((go) => setTimeout(go, Math.random() * 500 * 2 ** attempt));
      continue;
    }
    return { status: r.status, data: await r.json().catch(() => ({})) };
  }
}
