import qrcode from './vendor/qrcode.mjs';
import * as config from './config.js';
import { check, sha256 } from './draw.js';

// The demo is the default, so the shared link keeps working when AWS is torn down.
const wantsLive = config.ALWAYS_LIVE || new URLSearchParams(location.search).has('live');
const isDemo = !(wantsLive && config.API_URL && config.STATUS_URL);
const backend = await import(isDemo ? './demo.js' : './live.js');
const main = document.getElementById('main');

// ---------- small helpers ----------

// Text always goes in as text, never as HTML, so nothing from outside can run here.
function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...children.flat().filter((c) => c != null && c !== false));
  return el;
}

let beats = [];   // things on the current screen that change by themselves
function every(fn) { fn(); beats.push(fn); }
function live(tag, props, text) {
  const el = h(tag, props);
  every(() => { const t = String(text()); if (el.textContent !== t) el.textContent = t; });
  return el;
}

const art = (name) => h('img', { src: `art/${name}.svg`, class: name, alt: '' });
const count = (n) => Number(n).toLocaleString('en-IN');
const clockText = (s) => { s = Math.max(0, Math.ceil(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const longText = (s) => {
  if (s >= 86400) return `${Math.floor(s / 86400)}d ${Math.floor(s % 86400 / 3600)}h`;
  if (s >= 3600) return `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m`;
  return clockText(s);
};
const hour = (t) => new Date(t * 1000).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' });
const say = (text) => { document.getElementById('say').textContent = text; };
const box = isDemo ? 'sessionStorage' : 'localStorage';
const memory = {};   // used when the browser refuses to store anything
const load = (k) => { try { return window[box].getItem(k); } catch { return memory[k] ?? null; } };
const keep = (k, v) => { memory[k] = v; try { window[box].setItem(k, v); } catch { /* lasts until the tab closes */ } };

// ---------- who you are ----------

let secret = load('fan-secret');
if (!secret) {
  secret = [...crypto.getRandomValues(new Uint8Array(32))].map((b) => b.toString(16).padStart(2, '0')).join('');
  keep('fan-secret', secret);
}
const fanId = await sha256(secret);

// ---------- what we know ----------

const s = {
  loaded: false, status: null, me: null, trouble: false, offset: 0, movedAt: Date.now(),
  pace: [], busy: '', notice: '', checkout: false, refunded: false, fresh: false, joinedAt: 0, checkResult: null,
};
const now = () => Date.now() / 1000 + s.offset;
const joined = () => s.status && (backend.alreadyQueued || load(`joined:${s.status.sale_at}`) === 'yes');
const fanApi = (route, body) => backend.api(route, { secret, body });

function learn(me) {
  if (me.now) s.offset = me.now - Date.now() / 1000;
  s.me = me;
}

function scene() {
  if (location.hash === '#/staff') return 'staff';
  if (!s.loaded) return s.trouble ? 'error' : 'loading';
  if (!s.status) return 'empty';
  const { state } = s.status, me = s.me;
  if (me?.state === 'bought') return 'ticket';
  if (s.refunded) return 'refunded';
  if (joined() && !me) return s.trouble ? 'error' : 'loading';
  if (me?.state === 'holding') return me.hold_until <= now() ? 'lapsed' : s.checkout ? 'checkout' : 'hold';
  if (me?.state === 'in') return me.turn_until <= now() ? 'lapsed' : 'turn';
  if (state === 'closed') return 'soldout';
  if (me?.state === 'lapsed') return 'lapsed';
  if (!joined()) return 'event';
  return me?.number && state === 'selling' ? 'queue' : 'drawing';
}

// ---------- keeping up to date ----------

let timer;
async function poll() {
  clearTimeout(timer);
  try {
    const status = await backend.status(fanId);
    if (status) {
      if (status.now) s.offset = status.now - Date.now() / 1000;   // demo only
      if (status.updated_at !== s.status?.updated_at) s.movedAt = Date.now();
      if (status.state === 'selling' && status.serving !== s.pace.at(-1)?.[1]) {
        s.pace = [...s.pace, [Date.now() / 1000, status.serving]].slice(-30);
      }
    }
    s.status = status;
    s.loaded = true;
    if (joined()) await refreshMe();
    s.trouble = false;
  } catch {
    s.trouble = true;
  }
  render();
  timer = setTimeout(poll, wait() * 1000);
}

async function refreshMe() {
  const { status, me } = s;
  // Waiting fans only read the small public file. We ask the API when something may have changed for you.
  const turnMayBeHere = me?.number && status.serving >= me.number;
  const needsNumber = status.state !== 'open' && status.state !== 'drawing' && !me?.number;
  if (me && !turnMayBeHere && !needsNumber && status.state !== 'closed') return;
  if (me?.state === 'bought') return;
  const r = await fanApi('GET /me');
  if (r.status === 429 || r.status === 503) return;   // a rush: keep what we know and ask again soon
  if (r.status !== 200) throw new Error('me');
  learn(r.data);
  // Still unknown after a while: the click may have been lost. Joining twice is harmless.
  if (s.me.state === 'joining' && status.state !== 'closed' && Date.now() - s.joinedAt > 20000) {
    s.joinedAt = Date.now();
    await backend.join(fanId);
  }
}

function wait() {
  if (isDemo) return 1;
  if (s.trouble) return 5 + Math.random() * 5;
  if (!s.status) return 30;
  if (s.status.state === 'open') return Math.min(60, Math.max(3, (s.status.sale_at - now()) / 2)) + Math.random() * 3;
  if (s.status.state === 'closed') return 60;
  const ahead = s.me?.number ? s.me.number - s.status.serving : 0;
  return (ahead > 1000 ? 60 : ahead > 200 ? 15 : 5) + Math.random() * 2;   // fans far back ask less often
}

// ---------- what you can do ----------

const words = {
  not_your_turn: 'It is not your turn yet. Your place is safe.',
  turn_missed: 'Your turn has ended.',
  sold_out: 'Every seat is held or sold at this moment. If one comes back during your turn, you can still take it.',
  hold_expired: 'Your hold has ended.', unknown_hold: 'That hold is no longer yours.', already_bought: 'You already have a ticket.',
};

async function act(name, job) {
  if (s.busy) return;
  s.busy = name; s.notice = '';
  render();
  try { await job(); } catch { s.notice = 'We could not reach the ticket office. Nothing was lost. Please try again.'; }
  s.busy = '';
  render();
  if (s.notice) say(s.notice);
}

const answer = (r) => {
  if (r.status === 200) return r.data;
  s.notice = words[r.data.error] || 'The ticket office is very busy. Please try again.';
  return null;
};

const doJoin = () => act('join', async () => {
  await backend.join(fanId);
  s.joinedAt = Date.now();
  keep(`joined:${s.status.sale_at}`, 'yes');
  s.me = { state: 'joining' };
  poll();
});
const doHold = () => act('hold', async () => {
  const got = answer(await fanApi('POST /hold'));
  if (got) { s.checkout = false; learn({ ...s.me, ...got, state: 'holding' }); }
  else await refreshNow();
});
const doPay = (test_result) => act(test_result, async () => {
  const got = answer(await fanApi('POST /pay', { hold_id: s.me.hold_id, test_result }));
  if (!got) return refreshNow();
  if (got.state === 'declined') s.notice = 'The test payment was declined. Your seat is still held, so you can try again.';
  if (got.state === 'refunded') s.refunded = true;
  if (got.state === 'paid') { s.fresh = true; s.me = { ...s.me, state: 'bought', seat: got.seat, ticket: got.ticket }; }
});
const doRequeue = () => act('requeue', async () => {
  const got = answer(await fanApi('POST /requeue'));
  if (got) { s.refunded = false; s.checkout = false; s.pace = []; learn(got); }
});
async function refreshNow() {
  const r = await fanApi('GET /me');
  if (r.status === 200) learn(r.data);
}

function button(label, name, onclick, plain) {
  const el = h('button', { class: plain ? 'btn plain' : 'btn', type: 'button', onclick });
  every(() => {
    el.setAttribute('aria-disabled', String(Boolean(s.busy)));
    const text = s.busy === name ? 'One moment…' : label;
    if (el.textContent !== text) el.textContent = text;
  });
  return el;
}
const notice = () => {
  const el = live('p', { class: 'note' }, () => s.notice);
  every(() => { el.hidden = !s.notice; });
  return el;
};
const title = (text) => h('h1', { tabindex: '-1' }, text);

// ---------- screens ----------

const plain = (...children) => h('div', { class: 'wrap' }, h('div', { class: 'stack narrow' }, children));

function tide(level, flagText, marks) {
  const water = h('div', { class: 'water' }, h('i'), h('b'));
  every(() => { water.style.transform = `translateY(${100 - level()}%)`; });
  // The flag sits where the water will be when your turn comes.
  return h('div', { class: 'tide', 'aria-hidden': 'true' }, art('sun'), water,
    h('div', { class: 'post' }, marks.map(([at, text]) => h('span', { style: `top:${100 - at}%` }, text))),
    h('div', { class: 'flag', style: 'top:14%' }, flagText));
}
const TOP = 86, LOW = 9;   // water height, in percent, when it reaches the flag and when nobody is in yet

function fairness() {
  const out = h('div', { class: 'stack' });
  const show = () => {
    const r = s.checkResult;
    out.replaceChildren(...(r === 'busy' ? [h('p', {}, 'Checking…')] : r === 'failed' ? [h('p', {}, 'The draw file could not be read. Try again in a moment.')]
      : r ? [h('p', { class: 'note' }, r.seedKept && r.orderHonest
        ? `It checks out. Your browser repeated the draw for ${count(r.fans)} fans and got the same order. The secret number matches the fingerprint shown before the sale.`
        : 'This does not match. The published order is not the one the draw gives.')] : []));
  };
  show();
  const run = async () => {
    s.checkResult = 'busy'; show();
    try { s.checkResult = await check(await backend.draw(), promised()); } catch { s.checkResult = 'failed'; }
    show();
    say(out.textContent);
  };
  return h('details', {}, h('summary', {}, 'How do I know this is fair?'),
    h('div', { class: 'stack' },
      h('p', {}, 'Everyone who joined before the sale got a random place. The draw uses a secret number. We show its fingerprint before the sale and the number itself afterwards, so nobody can swap it.'),
      h('p', {}, 'Fingerprint: ', live('code', {}, promised)),
      s.status.state === 'selling' || s.status.state === 'closed'
        ? h('button', { class: 'btn plain', type: 'button', onclick: run }, 'Repeat the draw in my browser') : null, out));
}
// Remember the fingerprint from before the draw, so a later swap would show.
function promised() {
  const k = `hash:${s.status.sale_at}`;
  if (!load(k)) keep(k, s.status.seed_hash);
  return load(k);
}

const screens = {
  loading: () => plain(title('Opening the doors'), h('p', { role: 'status' }, 'Getting the latest from the ticket office…')),

  empty: () => plain(title('No sale is planned yet'), h('p', {}, 'When the next sale is announced, it will appear here. This page checks by itself.')),

  error: () => plain(title('We cannot reach the ticket office'),
    h('p', {}, 'If you already joined, your place is safe. It is saved in this browser. This page keeps trying by itself.'),
    h('button', { class: 'btn', type: 'button', onclick: poll }, 'Try now')),

  event: () => {
    const open = s.status.state === 'open';
    return h('div', {},
      h('section', { class: 'poster' }, art('sun'), art('waves'),
        h('div', { class: 'wrap', style: 'padding-inline:0' },
          h('h1', { tabindex: '-1', 'aria-label': 'High Tide' }, h('span', {}, 'HIGH'), h('span', {}, 'TIDE')),
          h('div', { class: 'pitch' },
            h('p', {}, open ? 'One night, 500 tickets. Join before the sale and you get the same chance as everyone else.'
              : 'The sale is running. Join now and you go to the back of the queue.'),
            open ? h('div', { class: 'count' }, 'Sale starts in', live('span', { class: 'num' }, () => longText(Math.max(0, s.status.sale_at - now()))))
              : h('div', { class: 'count' }, live('span', { class: 'num' }, () => count(s.status.seats_left)), 'seats left right now'),
            button(open ? 'Join the draw' : 'Join the queue', 'join', doJoin), notice()))),
      h('section', { class: 'how', 'aria-label': 'How it works' }, h('div', { class: 'wrap' },
        h('div', {}, h('h2', {}, 'Join any time before'), h('p', {}, 'Being first does not help, so there is no need to rush. You need no account.')),
        h('div', {}, h('h2', {}, 'Get a random place'), h('p', {}, 'When the sale starts, everyone who joined is shuffled. You can check the draw yourself.')),
        h('div', {}, h('h2', {}, 'Take your seat'), h('p', {}, 'When your turn comes you have 2 minutes to take a seat, then 5 minutes to pay.')))));
  },

  drawing: () => {
    const early = s.status.state === 'open';
    const shuffling = s.status.state === 'drawing';
    return h('div', { class: 'wrap room' },
      tide(() => LOW + 2, early ? 'In the draw' : 'Your place', [[TOP, ''], [62, ''], [38, '']]),
      h('div', { class: 'stack' },
        title(early ? 'You are in the draw' : shuffling ? 'Drawing places' : 'Finding your place'),
        h('p', {}, early ? 'Nothing to do now. At the start of the sale everyone gets a random place, and yours will appear here.'
          : shuffling ? 'Everyone who joined on time is being shuffled. This takes less than a minute.'
            : 'You have joined. Your place will appear in a moment.'),
        early && h('div', { class: 'count' }, 'Sale starts in', live('span', { class: 'num' }, () => longText(Math.max(0, s.status.sale_at - now())))),
        safe(), h('div', {}, fairness())));
  },

  queue: () => {
    const mine = s.me.number;
    const ahead = () => Math.max(0, mine - s.status.serving - 1);
    const level = () => LOW + (TOP - LOW) * Math.min(1, Math.max(0, s.status.serving / mine));
    const marks = [1, 2 / 3, 1 / 3].map((f) => [LOW + (TOP - LOW) * f, count(Math.max(1, Math.round(mine * f)))]);
    const paused = () => Date.now() - s.movedAt > 30000 || s.status.updated_at === 0;
    return h('div', { class: 'wrap room' }, tide(level, 'You', marks),
      h('div', { class: 'stack' },
        h('div', {}, title('People ahead of you'), live('div', { class: 'num big', style: 'margin-top:.75rem' }, () => count(ahead()))),
        h('dl', { class: 'facts' },
          h('div', {}, h('dt', {}, 'Your place'), h('dd', {}, count(mine))),
          h('div', {}, h('dt', {}, 'Now letting in'), live('dd', {}, () => count(s.status.serving))),
          h('div', {}, h('dt', {}, 'Seats left'), live('dd', {}, () => count(s.status.seats_left)))),
        live('p', { style: 'font-weight:600' }, () => {
          if (s.trouble) return 'We lost the connection, so these numbers may be old. Your place is safe and we keep trying.';
          if (paused()) return 'The queue is paused. Your place is safe. It will carry on from the same number.';
          return pace(ahead());
        }),
        live('p', {}, () => (ahead() >= s.status.seats_left
          ? 'More people are ahead of you than there are seats left. Some will not buy, so seats can still come back, but you may miss out.' : '')),
        safe(), h('div', {}, fairness())));
  },

  turn: () => plain(title('It’s your turn'),
    h('p', {}, 'A seat is waiting for you. Take it before the time runs out.'),
    timeLeft(() => s.me.turn_until, 120, 'to take your seat'), notice(), button('Take my seat', 'hold', doHold)),

  hold: () => plain(title('This seat is yours for now'), seat(
    h('p', {}, 'Nobody else can take it while the time is running.'),
    h('div', { class: 'row' }, h('button', { class: 'btn', type: 'button', onclick: () => { s.checkout = true; render(); } }, 'Continue to payment')))),

  checkout: () => plain(title('Test payment'), seat(
    h('p', {}, h('strong', {}, 'This is a test. No money moves'), ' and we never ask for card details. Choose how the payment should end.'),
    notice(),
    h('div', { class: 'row' }, button('Approve the payment', 'approve', () => doPay('approve')),
      button('Decline it', 'decline', () => doPay('decline'), true)))),

  ticket: () => {
    const qr = qrcode(0, 'M');
    qr.addData(s.me.ticket);
    qr.make();
    const n = qr.getModuleCount(), quiet = 4;
    let path = '';
    for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (qr.isDark(y, x)) path += `M${x + quiet} ${y + quiet}h1v1h-1z`;
    const image = h('img', { class: 'qr', alt: `QR code for seat ${s.me.seat}`, src: `data:image/svg+xml,${encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${n + 2 * quiet} ${n + 2 * quiet}" shape-rendering="crispEdges"><path fill="#fff" d="M0 0h99v99H0z"/><path d="${path}"/></svg>`)}` });
    const fresh = s.fresh;
    s.fresh = false;
    return h('div', { class: 'wrap stack' }, title('You’re going'),
      h('div', { class: fresh ? 'ticket fresh' : 'ticket' },
        h('div', { class: 'body' }, h('div', { class: 'art' }, art('sun'), art('waves'), h('p', {}, 'HIGH', h('br'), 'TIDE')),
          h('div', { class: 'info' }, h('div', {}, h('div', {}, 'Seat'), h('div', { class: 'num' }, s.me.seat)), h('strong', {}, 'Admit one'))),
        h('div', { class: 'tear' }, image, h('div', {}, h('strong', {}, 'Show this at the door'), h('p', {}, h('code', {}, s.me.ticket))))),
      h('p', { class: 'no-print' }, 'This code works once, so do not share a photo of it. The ticket is saved in this browser. Print it or save it to be safe.'),
      h('div', { class: 'row no-print' }, h('button', { class: 'btn', type: 'button', onclick: () => print() }, 'Print or save')));
  },

  lapsed: () => {
    const over = s.status.state === 'closed';
    return plain(title(s.me.hold_id || s.me.state === 'holding' ? 'Your hold ran out' : 'You missed your turn'),
      h('p', {}, over ? 'The sale has ended, so no more places are being given out.'
        : 'The seat went back on sale so that someone else can have it. You can join again at the back of the queue.'),
      notice(), !over && button('Go to the back of the queue', 'requeue', doRequeue));
  },

  refunded: () => plain(title('That payment came too late'),
    h('p', {}, 'Your 5 minutes had ended, so the seat was no longer yours. The test payment was refunded.'),
    notice(), s.status.state !== 'closed' && button('Go to the back of the queue', 'requeue', doRequeue)),

  soldout: () => {
    const gone = s.status.seats_left === 0;
    return h('div', {}, h('section', { class: 'poster' }, art('sun'), art('waves'),
      h('div', { class: 'wrap', style: 'padding-inline:0' },
        h('h1', { tabindex: '-1', 'aria-label': gone ? 'Sold out' : 'Sale over' }, h('span', {}, gone ? 'SOLD' : 'SALE'), h('span', {}, gone ? 'OUT' : 'OVER')),
        h('div', { class: 'pitch' }, h('p', {}, gone ? 'All 500 tickets have gone. Each seat was sold once.' : 'The sale has ended. Thank you for waiting.'),
          joined() && h('p', {}, 'You did not get a ticket this time.'), h('div', {}, fairness())))));
  },

  staff: staffScreen,
};

const safe = () => h('p', {}, isDemo ? 'You can close this page and come back. In a real sale your place is saved in this browser.'
  : 'You can close this page and come back in this browser. Your place is saved here, so do not clear your browsing data.');

function pace(ahead) {
  const [first, last] = [s.pace[0], s.pace.at(-1)];
  const moved = last && last[1] - first[1], took = last && last[0] - first[0];
  if (!moved || took < 6) return 'The queue moves as seats come free.';
  const minutes = ahead / (moved / took) / 60;
  return minutes < 1 ? 'Less than a minute to go at this pace. Stay close.' : `About ${Math.ceil(minutes)} ${Math.ceil(minutes) === 1 ? 'minute' : 'minutes'} to go at this pace.`;
}

function timeLeft(until, whole, label) {
  const fill = h('i');
  every(() => { fill.style.transform = `scaleX(${Math.min(1, Math.max(0, (until() - now()) / whole))})`; });
  return h('div', { class: 'stack', style: 'width:100%;gap:.5rem' },
    h('div', { class: 'time' }, live('span', { class: 'num', role: 'timer' }, () => clockText(until() - now())), label),
    h('div', { class: 'fuse', 'aria-hidden': 'true' }, fill));
}
const seat = (...children) => h('div', { class: 'stub seat' },
  h('div', {}, h('div', {}, 'Seat'), h('div', { class: 'num big' }, s.me.seat)),
  timeLeft(() => s.me.hold_until, 300, 'left to pay'), children);

// ---------- organiser ----------

const staff = { key: '', stats: null, problem: '', result: '', timer: 0 };

function staffScreen() {
  if (!staff.stats) {
    const input = h('input', { id: 'key', type: 'password', autocomplete: 'off', required: true });
    const problem = live('p', { class: 'note', role: 'alert' }, () => staff.problem);
    every(() => { problem.hidden = !staff.problem; });
    return plain(title('Organiser'), h('form', { class: 'stack', style: 'width:100%', onsubmit: (e) => { e.preventDefault(); staff.key = input.value; readStats(); } },
      h('div', { style: 'width:100%' }, h('label', { for: 'key' }, 'Staff key'), input),
      isDemo && h('p', {}, 'In this demo, any key works.'), problem, h('button', { class: 'btn' }, 'Open the dashboard')));
  }
  const st = () => staff.stats;
  const total = () => st().sold + st().held + st().free;
  const part = (name) => { const el = h('i', { class: name }); every(() => { el.style.width = `${100 * st()[name] / total()}%`; }); return el; };
  const row = (label, small, value) => h('tr', {}, h('th', { scope: 'row' }, label, small && h('small', {}, small)), live('td', {}, value));
  const code = h('input', { id: 'code', autocomplete: 'off', spellcheck: 'false', required: true });
  const result = live('p', { class: 'note', role: 'status' }, () => staff.result);
  every(() => { result.hidden = !staff.result; });
  const phases = { open: 'Doors are open. The draw has not happened yet.', drawing: 'Places are being drawn.', selling: 'The sale is running.', closed: 'The sale has ended.' };
  return h('div', { class: 'wrap stack', style: 'justify-items:stretch' }, title('Organiser'),
    live('p', { style: 'font-weight:600' }, () => staff.problem || phases[st().state]),
    h('div', { class: 'split' },
      h('section', { class: 'sheet', 'aria-label': 'Sales' },
        h('div', { class: 'row', style: 'align-items:baseline' }, live('span', { class: 'num big' }, () => count(st().sold)), live('strong', {}, () => `of ${count(total())} sold`)),
        h('div', { class: 'bar', 'aria-hidden': 'true' }, part('sold'), part('held')),
        h('dl', { class: 'key' }, [['sold', 'Sold'], ['held', 'Held'], ['free', 'Free']].map(([k, label]) =>
          h('div', {}, h('dt', {}, h('i', { class: k }), label), live('dd', {}, () => count(st()[k]))))),
        h('table', { class: 'table' }, h('tbody', {},
          row('People waiting', '', () => count(st().waiting)),
          row('Let in so far', '', () => count(st().serving)),
          row('Failed messages', 'Requests that failed five times. Should be 0.', () => count(st().failed_messages)),
          row('Estimated AWS cost', 'From our cost model, not from your bill.', () => `$${(0.1 + st().queue * 0.000065).toFixed(2)}`)))),
      h('form', { class: 'sheet', 'aria-label': 'Check in a ticket', onsubmit: (e) => { e.preventDefault(); checkIn(code); } },
        h('h2', {}, 'Check in a ticket'),
        h('div', {}, h('label', { for: 'code' }, 'Code under the QR'), code), h('button', { class: 'btn' }, 'Check in'), result)));
}

async function readStats() {
  clearTimeout(staff.timer);
  try {
    const r = await backend.api('GET /stats', { staffKey: staff.key });
    if (r.status === 200) { staff.stats = r.data; staff.problem = ''; }
    else staff.problem = r.status === 401 ? 'That key is not right.' : 'No sale is set up, or the ticket office is busy.';
    if (r.status === 401) staff.stats = null;
  } catch { staff.problem = 'We cannot reach the ticket office. These numbers may be old.'; }
  render();
  if (staff.stats && location.hash === '#/staff') staff.timer = setTimeout(readStats, isDemo ? 2000 : 5000);
}

async function checkIn(input) {
  staff.result = 'Checking…';
  try {
    const r = await backend.api('POST /checkin', { staffKey: staff.key, body: { code: input.value.trim().toLowerCase() } });
    const d = r.data;
    staff.result = d.result === 'ok' ? `Let them in. Seat ${d.seat}.`
      : d.result === 'already_used' ? `Stop. Seat ${d.seat} was already checked in at ${hour(d.at)}.`
        : d.result === 'invalid' ? 'Stop. This ticket does not exist.'
          : r.status === 400 ? 'That is not a ticket code. It looks like 214. followed by 32 letters and numbers.' : 'Could not check. Try again.';
    if (d.result) input.value = '';
  } catch { staff.result = 'Could not reach the ticket office. Try again before letting them in.'; }
  input.focus();
}

// ---------- putting it on the page ----------

let shown = '';
function render() {
  const name = scene();
  // Rebuild only when the screen really changes, so focus and typing are never lost.
  const id = [name, name === 'staff' ? Boolean(staff.stats) : [s.status?.state, s.me?.number, s.me?.seat]].join();
  if (id === shown) { beats.forEach((fn) => fn()); return; }
  const first = !shown, [before] = shown.split(',');
  shown = id;
  if (before !== name) { if (!['hold', 'checkout'].includes(name)) s.checkout = false; }
  beats = [];
  main.replaceChildren(screens[name]());
  document.title = { turn: 'Your turn! High Tide', hold: 'Seat held. High Tide', ticket: 'Your ticket. High Tide' }[name] || 'High Tide: 500 tickets, drawn fairly';
  if (!first && before !== name) {
    main.querySelector('h1').focus({ preventScroll: true });
    scrollTo(0, 0);
    if (name === 'turn') say('It is your turn. You have two minutes to take your seat.');
  }
}

if (isDemo) {
  const bar = document.getElementById('demo');
  bar.hidden = false;
  bar.append(h('span', {}, h('strong', {}, 'Demo.'), ' Sample data, no real tickets.'),
    h('div', {}, h('button', { type: 'button', onclick: async () => { await backend.skip(); poll(); } }, 'Skip ahead'),
      h('button', { type: 'button', onclick: backend.startOver }, 'Start over')));
}
document.getElementById('foot').append(h('p', {}, 'High Tide is a made-up fest. This is a student project about selling tickets fairly.'),
  isDemo ? h('nav', { 'aria-label': 'Other states of this page' }, h('span', {}, 'See this page when:'),
    backend.offered.map(([k, label]) => h('a', { href: `?state=${k}` }, label)), h('a', { href: './' }, 'Normal')) : '');

addEventListener('hashchange', () => { if (location.hash === '#/staff' && staff.key) readStats(); render(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
setInterval(render, 250);
render();
poll();
