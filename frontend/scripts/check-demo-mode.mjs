// Builds the app twice (demo flag on, flag off) and asserts the intended differences.
// Assertions (chosen by inspecting both outputs; minification dead-code-eliminates PUBLIC_DEMO branches):
//  - demo build contains "works when you run the app locally" (DemoUnavailable); normal build does not
//  - normal build contains the "Make a pick on the Picks page" CTA; demo build does not
//  - both builds' index.html contain "Sports Live"
//  - both builds lack the dev-only /dev/viz playground: no "/dev/viz", no playground heading or
//    "Synthetic fixture" text, no VizPlayground asset (shared helper: demo-assertions.mjs)
import { spawnSync } from 'node:child_process';
import { readdirSync, readFileSync, rmSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { absenceAssertions } from './demo-assertions.mjs';

const root = fileURLToPath(new URL('..', import.meta.url));
const viteBin = join(root, 'node_modules', 'vite', 'bin', 'vite.js');
const dirs = { on: join(root, 'dist-check-demo-on'), off: join(root, 'dist-check-demo-off') };

function build(outDir, demo) {
  const env = { ...process.env, VITE_API_URL: process.env.VITE_API_URL || 'https://api.example.invalid' };
  delete env.VITE_PUBLIC_DEMO;
  if (demo) env.VITE_PUBLIC_DEMO = 'true';
  const r = spawnSync(process.execPath, [viteBin, 'build', '--outDir', outDir, '--emptyOutDir'], {
    cwd: root, env, stdio: 'pipe', encoding: 'utf8',
  });
  if (r.status !== 0) throw new Error(`vite build failed (demo=${demo}):\n${r.stdout}\n${r.stderr}`);
}

function walk(dir) {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}
const bundle = (dir) =>
  walk(dir).filter((f) => /\.(js|html)$/.test(f)).map((f) => readFileSync(f, 'utf8')).join('\n');

let failed = false;
function assert(label, ok) {
  console.log(`${ok ? 'PASS' : 'FAIL'}: ${label}`);
  if (!ok) failed = true;
}

try {
  build(dirs.on, true);
  build(dirs.off, false);
  const on = bundle(dirs.on);
  const off = bundle(dirs.off);
  assert('demo build contains "works when you run the app locally"', on.includes('works when you run the app locally'));
  assert('normal build lacks "works when you run the app locally"', !off.includes('works when you run the app locally'));
  assert('normal build contains the "Make a pick" CTA', off.includes('Make a pick on the Picks page'));
  assert('demo build lacks the "Make a pick" CTA', !on.includes('Make a pick on the Picks page'));
  assert('demo index.html says Sports Live', readFileSync(join(dirs.on, 'index.html'), 'utf8').includes('Sports Live'));
  assert('normal index.html says Sports Live', readFileSync(join(dirs.off, 'index.html'), 'utf8').includes('Sports Live'));
  for (const [name, dir, text] of [['demo', dirs.on, on], ['normal', dirs.off, off]]) {
    for (const a of absenceAssertions(walk(dir), text)) assert(`${name} build: ${a.label}`, a.ok);
  }
} catch (e) {
  console.error(e.message);
  failed = true;
} finally {
  for (const d of Object.values(dirs)) rmSync(d, { recursive: true, force: true });
}
if (failed) {
  console.error('check:demo failed');
  process.exit(1);
}
