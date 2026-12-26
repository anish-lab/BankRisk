import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import test from 'node:test';

function moduleUrl(name, replacements = {}) {
  let source = readFileSync(new URL(`../src/${name}.ts`, import.meta.url), 'utf8');
  for (const [before, after] of Object.entries(replacements)) source = source.replaceAll(`'${before}'`, `'${after}'`);
  return 'data:text/javascript;base64,' + Buffer.from(stripTypeScriptTypes(source)).toString('base64');
}

const format = await import(moduleUrl('portfolio-format', {
  './credit-api': moduleUrl('credit-api', { './api': 'data:text/javascript,export const request = undefined' }),
  './format': moduleUrl('format'),
}));

test('portfolio money formats declared currency/scale and keeps missing values unavailable', () => {
  assert.equal(format.portfolioMoney('100000', { currency: 'INR', scale: 'millions' }), '₹10,000.00 crore');
  assert.equal(format.portfolioMoney('1000', { currency: 'INR', scale: 'crores' }), '₹1,000.00 crore');
  assert.equal(format.portfolioMoney('5.6', { currency: 'INR', scale: 'crores' }), '₹5.60 crore');
  assert.equal(format.portfolioMoney('1000', { currency: 'USD', scale: 'units' }), 'USD 1,000.00');
  assert.equal(format.portfolioMoney('250', { currency: 'USD', scale: 'millions' }), 'USD 250.00 million');
  assert.equal(format.portfolioMoney(null, { currency: 'INR', scale: 'crores' }), 'Unavailable');
  assert.equal(format.portfolioMoney('', { currency: 'INR', scale: 'crores' }), 'Unavailable');
  assert.equal(format.toDisplayAmountInput('100000', { currency: 'INR', scale: 'millions' }), '10000');
  assert.equal(format.fromDisplayAmountInput('10000', { currency: 'INR', scale: 'millions' }), '100000');
  assert.equal(format.portfolioMoney('1.125', { currency: 'INR', scale: 'lakhs' }, 5), '₹0.01125 crore');
  assert.equal(format.fromDisplayAmountInput('0.01125', { currency: 'INR', scale: 'lakhs' }), '1.125');
  assert.equal(format.toDisplayAmountInput('1.125', { currency: 'INR', scale: 'units' }), '1.125');
  assert.match(format.portfolioMoney('1.12345', { currency: 'USD', scale: 'unspecified' }), /USD 1\.12345.*unit unknown/);
});

test('security classification is independent of recovery coverage', () => {
  const group = (category, ead) => ({ category, exposure: { ead } });
  const summarize = (...security) => format.securityExposure({ groups: { security }, collateral_covered_ead: '1000' });
  assert.equal(summarize(group('secured', '1000')).secured, '1000');
  assert.equal(summarize(group('unsecured', '1000')).secured, '0');
  assert.equal(summarize(group('secured', '400'), group('unsecured', '600')).secured, '400');
  assert.deepEqual(summarize(group(null, '1000')), { secured: null, unclassified: '1000', hasUnclassified: true });
  assert.equal(summarize(group('secured', null)).secured, null);
  assert.equal(summarize().secured, null);
});

test('absolute rate deltas use percentage points and preserve missing values', () => {
  assert.equal(format.percentagePoints('-0.025'), '−2.50 pp');
  assert.equal(format.percentagePoints('0'), '0.00 pp');
  assert.equal(format.percentagePoints(null), 'Unavailable');
  assert.equal(format.portfolioPercent('-0.25'), '−25.00%');
});

test('candidate findings distinguish adverse breaches, satisfied binding checks and missing evidence', () => {
  assert.deepEqual(format.candidateReview({
    checks: [
      { code: 'lending_budget', status: 'satisfied', scenario: null },
      { code: 'stressed-loss', status: 'breached', scenario: 'IT downturn' },
      { code: 'required_stress_evidence', status: 'incomplete', scenario: 'Severe' },
    ],
    binding: ['lending_budget', 'stressed-loss'],
    missing: ['constraint:required_stress_evidence', 'credit:WIPRO'],
    affordability: [],
  }), {
    breached: ['Stressed loss · IT downturn'],
    binding: ['Lending budget'],
    missing: ['Required stressed loss evidence · Severe', 'Credit evidence · WIPRO'],
  });
});

test('risk-return plot retains exact values and excludes known-only loss', () => {
  const candidate = (ordinal, loss, profit, status) => ({
    ordinal, status, total: { risk: { expected_loss: loss, known_loss: '5' }, profitability: { risk_adjusted_profit: profit } },
  });
  assert.deepEqual(format.optimizationPlotPoints([
    candidate(1, null, '3', 'incomplete'),
    candidate(2, '1.1234567890123456789', '0', 'feasible'),
    candidate(3, '0', '-2.75', 'infeasible'),
    candidate(4, '1', null, 'incomplete'),
  ]), [
    { ordinal: 2, loss: '1.1234567890123456789', profit: '0', status: 'feasible' },
    { ordinal: 3, loss: '0', profit: '-2.75', status: 'infeasible' },
  ]);
});

test('partial expected loss is strictly distinguished from complete portfolio loss', () => {
  const partial = format.lossStatusSummary(
    {
      expected_loss: null,
      known_loss: '5.6',
      known_exposure: '900',
      missing_risk_exposure: '100',
      missing_ead_committed: '0',
      coverage: '0.9',
      loss_to_ead: null,
      weighted_pd: null,
      weighted_lgd: null,
      pd_covered_ead: '900',
      lgd_covered_ead: '900',
      uncovered_facility_ids: ['Wipro'],
    },
    { currency: 'INR', scale: 'crores' }
  );
  assert.equal(partial.complete, false);
  assert.equal(partial.headline, 'Unavailable');
  assert.equal(partial.badge, 'Partial known loss only');
  assert.match(partial.detail, /₹5\.60 crore/);
  assert.match(partial.detail, /90\.0%/);

  const complete = format.lossStatusSummary(
    {
      expected_loss: '7',
      known_loss: '7',
      known_exposure: '1000',
      missing_risk_exposure: '0',
      missing_ead_committed: '0',
      coverage: '1',
      loss_to_ead: '0.007',
      weighted_pd: '0.02',
      weighted_lgd: '0.35',
      pd_covered_ead: '1000',
      lgd_covered_ead: '1000',
      uncovered_facility_ids: [],
    },
    { currency: 'USD', scale: 'units' }
  );
  assert.equal(complete.complete, true);
  assert.equal(complete.headline, 'USD 7.00');
  assert.equal(complete.badge, 'Complete loss');
});

test('portfolio versions and stale-run detection remain explicit', () => {
  assert.deepEqual(format.portfolioVersionCaption(3, 2, 1), {
    editing: 'v3',
    executing: 'v2',
    results: 'v1',
    mismatched: true,
  });
  assert.equal(format.portfolioVersionCaption(2, null, 2).mismatched, false);
  assert.equal(format.isStalePortfolioRun({ config_version_id: 'v1' }, 'v2'), true);
  assert.equal(format.isStalePortfolioRun({ config_version_id: 'v2' }, 'v2'), false);
});

test('ownership and write access respect owner-and-admin privacy model', () => {
  assert.equal(format.canViewPortfolio('admin', 'other-id', 'admin-id'), true);
  assert.equal(format.canViewPortfolio('analyst', 'owner-id', 'owner-id'), true);
  assert.equal(format.canViewPortfolio('analyst', 'owner-id', 'other-id'), false);
  assert.equal(format.canViewPortfolio('viewer', 'owner-id', 'owner-id'), true);
  assert.equal(format.canViewPortfolio('viewer', 'owner-id', 'viewer-id'), false);

  assert.equal(format.canWritePortfolio('admin', 'other-id', 'admin-id'), true);
  assert.equal(format.canWritePortfolio('analyst', 'owner-id', 'owner-id'), true);
  assert.equal(format.canWritePortfolio('analyst', 'owner-id', 'other-id'), false);
  assert.equal(format.canWritePortfolio('analyst', null, 'owner-id'), true);
  assert.equal(format.canWritePortfolio('viewer', 'viewer-id', 'viewer-id'), false);
});

test('scenario ranking excludes incomplete scenarios and Pareto uses backend ordinals only', () => {
  const rank = {
    key: { basis: { currency: 'INR', scale: 'crores' }, kind: 'contractual', converted: false },
    metric: 'expected_loss',
    ranked_best_first: [['Baseline', '4'], ['Moderate', '10']],
    worst: 'Moderate',
    unavailable: ['Incomplete Stress'],
  };
  assert.deepEqual(format.rankStatusLabel(rank, 'Baseline'), { rank: 1, value: '4', excluded: false });
  assert.deepEqual(format.rankStatusLabel(rank, 'Incomplete Stress'), { rank: null, value: null, excluded: true });

  const frontiers = [{ pricing_end: null, profit_basis: 'pre_tax', ordinals: [4, 7], selections: [] }];
  assert.equal(format.isFrontierOrdinal(4, frontiers), true);
  assert.equal(format.isFrontierOrdinal(5, frontiers), false);
  assert.equal(format.isFrontierOrdinal(4, []), false);
});

test('print memorandum applicability labels distinguish run kinds and truncation', () => {
  assert.equal(format.portfolioMemoApplicability(null).ready, false);
  const stress = format.portfolioMemoApplicability({ kind: 'stress', status: 'incomplete', truncated: false });
  assert.equal(stress.includesStress, true);
  assert.equal(stress.includesOptimization, false);
  assert.match(stress.label, /Stress testing · Incomplete/);

  const opt = format.portfolioMemoApplicability({ kind: 'optimization', status: 'complete', truncated: true });
  assert.equal(opt.includesOptimization, true);
  assert.match(opt.label, /truncated/i);
});
