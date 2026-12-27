// A pretend backend with sample data. It follows the same rules and answers in the same
// shape as src/api.py, only faster, so the website cannot tell the difference.
import { order, sha256 } from './draw.js';

const KEY = 'demo-drop';
const EARLY = 480, SEATS = 500, DRAW_SECONDS = 4, PER_SECOND = 8;
const scene = new URLSearchParams(location.search).get('state');
export const alreadyQueued = scene === 'paused';   // this sample shows a fan who is waiting
const clock = () => Date.now() / 1000;
const random = (bytes) => [...crypto.getRandomValues(new Uint8Array(bytes))]
  .map((b) => b.toString(16).padStart(2, '0')).join('');

let d = null;
try { d = JSON.parse(sessionStorage.getItem(KEY)); } catch { /* storage is off: start fresh */ }
if (!d) d = { saleAt: Math.floor(clock()) + 40, seed: random(16), joined: false };
const save = () => { try { sessionStorage.setItem(KEY, JSON.stringify(d)); } catch { /* fine */ } };
save();

const now = () => clock() + (d.skipped || 0);
const running = () => now() - d.saleAt - DRAW_SECONDS;
const tail = () => EARLY + Math.max(0, Math.min(140, Math.floor(running() * 2))) + (d.late || d.extra ? 60 : 0);
const serving = () => (running() < 0 ? 0 : Math.min(tail(), Math.floor(running() / 2) * 2 * PER_SECOND));
const sold = () => Math.min(SEATS - 9, Math.floor(serving() * 0.94));
const phase = () => (now() < d.saleAt ? 'open' : running() < 0 ? 'drawing' : 'selling');

async function shuffle() {
  // Sample fans, plus you if you joined in time. The draw itself is the real one.
  const others = await Promise.all(Array.from({ length: EARLY - 1 }, (_, i) => sha256(`sample fan ${i}`)));
  const you = d.joined && d.late ? await sha256('one more sample fan') : d.fan;
  return order(d.seed, [...others, you]);
}

async function drawn() {
  // Sample data only: before anything is shown, pick a seed that gives you a few moments in the queue.
  while (!d.seedChosen) {
    const place = (await shuffle()).indexOf(d.fan) + 1;
    if (place > 170 && place < 300) d.seedChosen = true;
    else d.seed = random(16);
  }
  d.order ||= await shuffle();
  save();
  return d.order;
}

export async function status(fan) {
  await new Promise((go) => setTimeout(go, 150));
  if (scene === 'loading') return new Promise(() => {});
  if (scene === 'error') throw new Error('sample outage');
  if (scene === 'empty') return null;
  d.fan ||= fan;
  await drawn();
  const t = Math.floor(now());
  const soldOut = scene === 'soldout';
  return {
    state: soldOut ? 'closed' : alreadyQueued ? 'selling' : phase(), sale_at: d.saleAt, ends_at: d.saleAt + 3600,
    serving: alreadyQueued ? 80 : serving(), queue: running() < 0 ? 0 : tail(),
    seats_left: soldOut ? 0 : alreadyQueued ? 425 : SEATS - sold(), seed_hash: await sha256(d.seed),
    updated_at: alreadyQueued ? 0 : t, now: now(),
  };
}

export async function draw() {
  return { seed: d.seed, seed_hash: await sha256(d.seed), order: await drawn() };
}

export async function join(fan) {
  await new Promise((go) => setTimeout(go, 500));
  if (d.joined) return;
  Object.assign(d, { joined: true, fan, late: phase() !== 'open', order: null });
  save();
}

async function me() {
  const t = now();
  if (alreadyQueued) return { state: 'waiting', number: 243, now: t };
  if (!d.joined || (running() < 0 && d.late)) return { state: 'joining' };
  if (d.ticket) return { state: 'bought', seat: d.seat, ticket: d.ticket, number: d.number, now: t };
  if (running() < 0) return { state: 'waiting', number: null, now: t };
  if (!d.number) d.number = d.late ? serving() + 60 : (await drawn()).indexOf(d.fan) + 1;
  if (d.holdId) {
    if (d.holdUntil <= t) return { state: 'lapsed', number: d.number, now: t };
    return { state: 'holding', hold_id: d.holdId, seat: d.seat, hold_until: d.holdUntil, number: d.number, now: t };
  }
  if (serving() < d.number && !d.turnUntil) { save(); return { state: 'waiting', number: d.number, now: t }; }
  d.turnUntil ||= Math.floor(t) + 120;
  save();
  return d.turnUntil <= t ? { state: 'lapsed', number: d.number, now: t }
    : { state: 'in', turn_until: d.turnUntil, number: d.number, now: t };
}

const no = (error, code = 409) => ({ status: code, data: { error } });
const yes = (data) => ({ status: 200, data });

export async function api(route, { body, staffKey } = {}) {
  await new Promise((go) => setTimeout(go, 350));
  const you = await me();
  switch (route) {
    case 'GET /me': return yes(you);
    case 'POST /hold':
      if (you.state === 'in') {
        d.holdId = random(16);
        d.holdUntil = Math.floor(now()) + 300;
        d.seat = String(1 + Math.floor(Math.random() * SEATS)).padStart(3, '0');
        save();
      } else if (you.state !== 'holding') return no('turn_missed');
      return yes({ hold_id: d.holdId, seat: d.seat, hold_until: d.holdUntil, now: now() });
    case 'POST /pay':
      if (d.ticket) return yes({ state: 'paid', seat: d.seat, ticket: d.ticket });
      if (body.hold_id !== d.holdId) return no('unknown_hold');
      if (body.test_result === 'decline') {
        return you.state === 'holding' ? yes({ state: 'declined', seat: d.seat, hold_until: d.holdUntil }) : no('hold_expired');
      }
      if (you.state !== 'holding') return yes({ state: 'refunded', seat: d.seat });
      d.ticket = `${d.seat}.${random(16)}`;
      save();
      return yes({ state: 'paid', seat: d.seat, ticket: d.ticket });
    case 'POST /requeue':
      if (you.state === 'lapsed') {
        Object.assign(d, { holdId: null, turnUntil: null, number: serving() + 60, extra: true });
        save();
      }
      return yes(await me());
    case 'POST /checkin': {
      if (!staffKey) return no('not_allowed', 401);
      if (!/^[0-9]{3}\.[0-9a-f]{32}$/.test(body.code)) return no('bad_code', 400);
      if (body.code !== d.ticket) return yes({ result: 'invalid' });
      if (d.checkedIn) return yes({ result: 'already_used', seat: d.seat, at: d.checkedIn });
      d.checkedIn = Math.floor(clock());
      save();
      return yes({ result: 'ok', seat: d.seat, at: d.checkedIn });
    }
    case 'GET /stats': {
      if (!staffKey) return no('not_allowed', 401);
      const held = serving() ? 7 : 0, mine = d.ticket ? 1 : 0;
      return yes({
        state: phase(), sold: sold() + mine, held, free: SEATS - sold() - mine - held, queue: serving() ? tail() : 0,
        serving: serving(), waiting: serving() ? tail() - serving() : 0, failed_messages: 0, now: now(),
      });
    }
    default: return no('not_found', 404);
  }
}

// ---------- the demo buttons ----------

export async function skip() {
  const you = await me();
  const jump = (seconds) => { if (seconds > 0) d.skipped = (d.skipped || 0) + seconds; };
  if (phase() === 'open') jump(d.saleAt - now() - 2);
  else if (you.state === 'waiting' && you.number) jump(d.saleAt + DRAW_SECONDS + (you.number - 30) / PER_SECOND - now());
  else if (you.state === 'in') jump(d.turnUntil - now() - 8);
  else if (you.state === 'holding') jump(d.holdUntil - now() - 15);
  save();
}

export function startOver() {
  try { sessionStorage.removeItem(KEY); } catch { /* fine */ }
  location.href = location.pathname;
}

export const offered = [['loading', 'Loading'], ['empty', 'No sale planned'], ['error', 'Connection lost'],
  ['paused', 'Queue paused'], ['soldout', 'Sold out']];
