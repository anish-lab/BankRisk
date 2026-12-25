import assert from 'node:assert/strict';
import test from 'node:test';

// Pure display-logic parity tests matching frontend/src/forecasts-api.ts helpers
function modelingHeatTone(val, min, max) {
  if (val === null || !Number.isFinite(val)) return 'heat-na';
  const span = max - min;
  if (span <= 0) return 'heat-mid';
  const ratio = (val - min) / span;
  if (ratio >= 0.72) return 'heat-high';
  if (ratio >= 0.38) return 'heat-mid';
  return 'heat-low';
}

function provenanceTag(source, status) {
  if (!source) return 'Unavailable';
  if (source === 'observed')
    return status === 'validated' ? 'Observed · validated' : 'Observed · provisional';
  if (source === 'historical_suggestion') return 'Historical suggestion';
  return 'Manual / illustrative';
}

test('modeling heatmap tones classify invalid, low, mid and high cells', () => {
  assert.equal(modelingHeatTone(null, 100, 200), 'heat-na');
  assert.equal(modelingHeatTone(Number.NaN, 100, 200), 'heat-na');
  assert.equal(modelingHeatTone(110, 100, 200), 'heat-low');
  assert.equal(modelingHeatTone(150, 100, 200), 'heat-mid');
  assert.equal(modelingHeatTone(190, 100, 200), 'heat-high');
  assert.equal(modelingHeatTone(100, 100, 100), 'heat-mid');
});

test('provenance tags distinguish observed, suggested, manual and missing states', () => {
  assert.equal(provenanceTag(undefined), 'Unavailable');
  assert.equal(provenanceTag('observed', 'validated'), 'Observed · validated');
  assert.equal(provenanceTag('observed', 'provisional'), 'Observed · provisional');
  assert.equal(provenanceTag('historical_suggestion'), 'Historical suggestion');
  assert.equal(provenanceTag('manual', 'user_supplied'), 'Manual / illustrative');
});

const ACRONYMS = {
  ev: 'EV',
  ebitda: 'EBITDA',
  ebit: 'EBIT',
  dcf: 'DCF',
  wacc: 'WACC',
  fcff: 'FCFF',
  cfads: 'CFADS',
  dso: 'DSO',
  dio: 'DIO',
  dpo: 'DPO',
};
const humanCheck = (text) =>
  text
    .replaceAll('_', ' ')
    .replace(/^./, (c) => c.toUpperCase())
    .replace(/\b[a-z]+\b/gi, (w) => ACRONYMS[w.toLowerCase()] ?? w);

test('financial acronyms capitalize consistently across labels and flags', () => {
  assert.equal(humanCheck('terminal_value_dominates_ev'), 'Terminal value dominates EV');
  assert.equal(humanCheck('comp_ev_to_ebitda_proxy'), 'Comp EV to EBITDA proxy');
  assert.equal(humanCheck('dcf_perpetual_growth'), 'DCF perpetual growth');
  assert.equal(humanCheck('wacc_fcff_cfads_ebit_dso_dio_dpo'), 'WACC FCFF CFADS EBIT DSO DIO DPO');
});

test('long decimal assumption formatting stays readable without rounding away stored input', () => {
  const display = (raw, maxFraction = 6) => {
    const m = /^([+-]?\d+)\.(\d+)$/.exec(raw.trim());
    if (!m || m[2].length <= maxFraction) return raw;
    return Number(raw).toFixed(maxFraction).replace(/0+$/, '').replace(/\.$/, '') || raw;
  };
  assert.equal(display('0.2023'), '0.2023');
  assert.equal(display('-0.00748549191569101261916459726627'), '-0.007485');
  assert.equal(display('0.1000000001'), '0.1');
});
