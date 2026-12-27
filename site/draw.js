// The same draw as src/draw.py, so a fan's own browser can check our work.
export async function sha256(text) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

export async function order(seed, fans) {
  const keyed = await Promise.all(fans.map(async (fan) => [await sha256(`${seed}:${fan}`), fan]));
  return keyed.sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([, fan]) => fan);
}

// Returns what a fan wants to know: is the seed the promised one, and is the order honest?
export async function check(file, promisedHash) {
  const seedKept = (await sha256(file.seed)) === promisedHash;
  const again = await order(file.seed, file.order);
  return { seedKept, orderHonest: again.every((fan, i) => fan === file.order[i]), fans: file.order.length };
}
