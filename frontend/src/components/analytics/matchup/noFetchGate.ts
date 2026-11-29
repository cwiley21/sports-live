// Test helper only: imported by matchup tests, never by production code.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect } from 'vitest';

const SRC = (f: string) => readFileSync(join(process.cwd(), 'src/components/analytics/matchup', f), 'utf8');
/** Only `import type { PlayerSearchHit } from '.../api/client'` may touch the API layer. */
export function assertNoFetch(file: string) {
  const text = SRC(file);
  const imports = text.split('\n').filter((l) => /^import\s/.test(l));
  for (const line of imports) {
    if (/^import type \{ [A-Za-z, ]+ \} from '\.\.\/\.\.\/\.\.\/api\/(client|nflAnalytics)';$/.test(line)) continue;
    expect(line, `${file}: ${line}`).not.toMatch(/hooks\/|@tanstack\/react-query|api\/|axios/);
  }
  expect(text).not.toMatch(/useQuery|fetch\(|playersAPI|nflAnalyticsAPI/);
}

