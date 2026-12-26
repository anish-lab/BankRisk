import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import test from 'node:test';

function moduleUrl(name, replacements = {}) {
  let source = readFileSync(new URL(`../src/${name}.ts`, import.meta.url), 'utf8');
  for (const [before, after] of Object.entries(replacements)) source = source.replaceAll(`'${before}'`, `'${after}'`);
  return 'data:text/javascript;base64,' + Buffer.from(stripTypeScriptTypes(source)).toString('base64');
}

const format = await import(moduleUrl('advisory-format', {
  './credit-api': moduleUrl('credit-api', { './api': 'data:text/javascript,export const request = undefined' }),
  './format': moduleUrl('format'),
}));

test('advisory retains declared financial units and unavailable amounts', () => {
  assert.equal(format.money('100000', 'INR', 'INR millions'), '₹10,000.00 crore');
  assert.equal(format.money('1.788000000', 'INR', 'synthetic units'), '1.788 units');
  assert.equal(format.money('120', 'INR', 'synthetic units'), '120 units');
  assert.equal(format.money('150', 'USD', 'millions'), 'USD 150.00 million');
  assert.equal(format.money('0', 'EUR', 'units'), 'EUR 0');
  assert.equal(format.money('150', 'USD', ''), '150 (unit unknown)');
  assert.equal(format.money(null, 'INR', 'millions'), 'Unavailable');
});

test('percentage edits preserve long exact decimal strings and leading fractions', () => {
  assert.equal(format.percentInput('10.1250000000000001'), '0.101250000000000001');
  assert.equal(format.percentEdit('0.101250000000000001'), '10.1250000000000001');
  assert.equal(format.percentInput('.5'), '0.005');
  assert.equal(format.percentInput(''), '');
  assert.equal(format.percent(null), 'Unavailable');
  assert.equal(format.percent('0'), '0.00%');
});

test('plots keep real zeroes and omit absent financial values', () => {
  const rows = [
    { ordinal: 1, borrower_or_debt_cost: '0', bank_raroc: '0.15' },
    { ordinal: 2, borrower_or_debt_cost: null, bank_raroc: '0.05' },
    { ordinal: 3, borrower_or_debt_cost: '15', bank_raroc: null },
  ];
  assert.deepEqual(format.plotPoints(rows, 'borrower_or_debt_cost', 'bank_raroc'), [{ row: rows[0], x: 0, y: 0.15 }]);
  assert.equal(format.isPareto(4, { method: 'pareto', candidate_ordinals: [4, 6] }), true);
  assert.equal(format.isPareto(5, { method: 'pareto', candidate_ordinals: [4, 6] }), false);
  assert.equal(format.isPareto(4, { method: 'weighted_ranking', candidate_ordinals: [4] }), false);
});

test('advisory versions, statuses, allocation and write permissions remain distinct', () => {
  assert.deepEqual(format.versionCaption(3, 2, 1), { editing: 'v3', executing: 'v2', results: 'v1' });
  assert.equal(format.statusLabels.incomplete, 'Incomplete');
  assert.equal(format.statusLabels.infeasible, 'Infeasible');
  assert.deepEqual(format.allocationParts({ loan: '.5', bond: '0', equity: '.5' }), [
    { name: 'loan', value: '.5', fraction: .5 }, { name: 'equity', value: '.5', fraction: .5 },
  ]);
  assert.deepEqual(format.allocationParts({ loan: null }), []);
  assert.equal(format.canWriteAdvisory('viewer'), false);
  assert.equal(format.canWriteAdvisory('analyst'), true);
  assert.equal(format.pendingJob('completed'), false);
});

test('comparison deltas preserve exact amounts, signs, zero and missing inputs', () => {
  assert.equal(format.decimalDifference('9007199254740993.000000000000000002', '9007199254740993.000000000000000001'), '0.000000000000000001');
  assert.equal(format.decimalDifference('-.5', '0.50'), '-1');
  assert.equal(format.decimalDifference('0.00', '0.0'), '0');
  assert.equal(format.decimalDifference(null, '0'), null);
  assert.equal(format.constraintLabel('DSCR@Base:2026-03-31'), 'DSCR · Base · 31 Mar 2026');
});

test('instrument applicability requires a complete allocation with exact 100% total', () => {
  const equity = { loan: '0', bond: '0', equity: '1.0' };
  const bond = { loan: '0', bond: '1', equity: '0' };
  const invalid = { loan: '1', bond: '0', equity: '0.000000000000000001' };
  assert.equal(format.allocationTotal(invalid), '1.000000000000000001');
  assert.equal(format.allocationTotal({ loan: '0', bond: '0', equity: '0' }), '0');
  assert.deepEqual(format.financingApplicability(equity), { loan: false, debt: false, equity: true });
  assert.deepEqual(format.financingApplicability(bond), { loan: false, debt: true, equity: false });
  assert.deepEqual(format.financingApplicability(invalid), { loan: null, debt: null, equity: null });
});
