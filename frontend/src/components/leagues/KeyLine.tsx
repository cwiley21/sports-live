import type { StandingsResponse } from '../../api/standings';

/** One-line key under the tables; omits terms that cannot appear in the data. */
export function KeyLine({ data }: { data: StandingsResponse }) {
  const teams = data.conferences.flatMap((c) => [
    ...c.seeded,
    ...c.divisions.flatMap((d) => d.teams),
  ]);
  const hasXYE = teams.some((t) => t.clincher === 'x' || t.clincher === 'y' || t.clincher === 'e');
  const hasStar = teams.some((t) => t.clincher === 'star');
  const terms = [
    'GB = games behind',
    `Diff = ${data.diff_label === 'run' ? 'run' : 'point'} differential`,
  ];
  if (data.has_last_ten) terms.push('L10 = last 10 games');
  if (hasXYE) {
    terms.push('x = clinched playoff spot', 'y = clinched division', 'e = eliminated');
  }
  if (hasStar) terms.push('* = clinched best record or bye');
  return <p className="lg-key">{terms.join(' · ')}</p>;
}
