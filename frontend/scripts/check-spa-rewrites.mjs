// Verifies vercel.json's SPA fallback: app deep links go to index.html, API and asset paths do not.
// Vercel treats a parenthesised `source` as a regular expression anchored to the whole path.
import { readFileSync } from 'node:fs';

const config = JSON.parse(readFileSync(new URL('../vercel.json', import.meta.url), 'utf8'));
const fallback = config.rewrites?.find((r) => r.destination === '/index.html');
if (!fallback) throw new Error('vercel.json has no rewrite to /index.html');

const re = new RegExp(`^${fallback.source.replace(/^\//, '\/')}$`);
const spa = [
  '/', '/scores', '/leagues', '/picks', '/stats', '/login', '/auth/callback', '/admin',
  '/games/nfl/401671234', '/games/nba/401705000', '/games/mlb/746001', '/games/401671234',
  '/players/nfl/3139477', '/teams/nba/13', '/sportradar-preview',
];
const notSpa = ['/api', '/api/', '/api/games', '/api/nba/games/1/stream', '/assets/index-abc123.js'];

const failures = [
  ...spa.filter((p) => !re.test(p)).map((p) => `expected SPA fallback for ${p}`),
  ...notSpa.filter((p) => re.test(p)).map((p) => `expected NO SPA fallback for ${p}`),
];
if (failures.length) {
  console.error(failures.join('\n'));
  process.exit(1);
}
console.log(`vercel.json SPA rewrite OK (${spa.length} deep links, ${notSpa.length} excluded paths)`);
