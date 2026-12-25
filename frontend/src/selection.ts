import type { Basis, Peer } from './api';

export function comparisonPeriods(periods: string[], end: string, count = 4) {
  return [...new Set([end, ...periods.filter((period) => period <= end)])]
    .sort()
    .slice(-count);
}

export function annualSlots(periods: string[]) {
  const known = [...new Set(periods)].sort();
  const slots: string[] = [];
  for (const [index, date] of known.entries()) {
    const previous = known[index - 1];
    if (
      previous &&
      date.slice(4) === previous.slice(4) &&
      date.slice(4) !== '-02-29'
    ) {
      const start = Number(previous.slice(0, 4));
      const end = Number(date.slice(0, 4));
      if (end - start <= 80)
        for (let year = start + 1; year < end; year++)
          slots.push(`${year}${date.slice(4)}`);
    }
    slots.push(date);
  }
  return slots;
}

export function comparablePeer(peer: Peer, basis: Basis, period: string) {
  return (
    peer.scope === basis.scope &&
    peer.reference_standard === basis.standard &&
    peer.currency === basis.currency &&
    peer.period_end === period &&
    (peer.target_company === null || peer.target_company === basis.company)
  );
}
