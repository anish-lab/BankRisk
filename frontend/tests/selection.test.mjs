import test from 'node:test';
import assert from 'node:assert/strict';
import {
  annualSlots,
  comparablePeer,
  comparisonPeriods,
} from '../src/selection.ts';

test('missing annual periods are explicit without assuming a changed fiscal year-end', () => {
  assert.deepEqual(annualSlots(['2021-03-31', '2023-03-31', '2025-06-30']), [
    '2021-03-31',
    '2022-03-31',
    '2023-03-31',
    '2025-06-30',
  ]);
});

test('period comparison retains the selected end and does not add values or future periods', () => {
  assert.deepEqual(
    comparisonPeriods(
      ['2021-03-31', '2023-03-31', '2023-03-31', '2026-03-31'],
      '2025-03-31',
      3
    ),
    ['2021-03-31', '2023-03-31', '2025-03-31']
  );
});

test('peer comparisons require matching scope, standard, currency, period and target', () => {
  const basis = {
    company: 'Target',
    scope: 'consolidated',
    standard: 'IND AS',
    currency: 'INR',
  };
  const peer = {
    scope: 'consolidated',
    reference_standard: 'IND AS',
    currency: 'INR',
    period_end: '2025-03-31',
    target_company: null,
  };
  assert.equal(comparablePeer(peer, basis, '2025-03-31'), true);
  assert.equal(
    comparablePeer({ ...peer, target_company: 'Target' }, basis, '2025-03-31'),
    true
  );
  for (const override of [
    { scope: 'standalone' },
    { reference_standard: null },
    { currency: 'USD' },
    { period_end: '2024-03-31' },
    { target_company: 'Another company' },
  ]) {
    assert.equal(
      comparablePeer({ ...peer, ...override }, basis, '2025-03-31'),
      false
    );
  }
});
