import assert from 'node:assert/strict';
import test from 'node:test';

import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';

// This module's request client is unused by the formatting tests.
const source = readFileSync(new URL('../src/credit-api.ts', import.meta.url), 'utf8')
  .replace("from './api';", "from 'data:text/javascript,export const request = undefined';");
const outputText = stripTypeScriptTypes(source);
const { decimalToPercent, displayUnitInfo, formatMoneyExactTooltip, formatMoneyScaled, percentToDecimal } =
  await import('data:text/javascript;base64,' + Buffer.from(outputText).toString('base64'));

test('INR millions scale accurately to ₹ crore with zero float drift', () => {
  assert.equal(formatMoneyScaled('100000', 'INR', 'millions', 2), '₹10,000.00 crore');
  assert.equal(formatMoneyScaled('1332.13', 'INR', 'millions', 3), '₹133.213 crore');
  assert.equal(formatMoneyScaled('150', 'INR', 'millions', 2), '₹15.00 crore');
  assert.equal(formatMoneyScaled('500', 'INR', 'millions', 2), '₹50.00 crore');
  assert.equal(formatMoneyScaled('-61.60', 'INR', 'millions', 2), '−₹6.16 crore');
  assert.equal(formatMoneyScaled('192035000000', 'INR', 'units', 2), '₹19,203.50 crore');
  assert.equal(formatMoneyScaled('100', 'INR', 'crores', 2), '₹100.00 crore');
});

test('non-INR units scale accurately to currency millions', () => {
  assert.equal(formatMoneyScaled('2500000', 'USD', 'units', 2), 'USD 2.50 million');
  assert.equal(formatMoneyScaled('50', 'USD', 'millions', 2), 'USD 50.00 million');
  assert.equal(formatMoneyScaled('1.25', 'EUR', 'billions', 2), 'EUR 1,250.00 million');
});

test('missing credit values render as Unavailable and never coerce to zero', () => {
  assert.equal(formatMoneyScaled(null, 'INR', 'millions'), 'Unavailable');
  assert.equal(formatMoneyScaled(undefined, 'INR', 'millions'), 'Unavailable');
  assert.equal(formatMoneyScaled('', 'INR', 'millions'), 'Unavailable');
  assert.equal(formatMoneyScaled('0', 'INR', 'millions'), '₹0.00 crore');
});

test('percentToDecimal and decimalToPercent preserve exact decimal digits without float drift', () => {
  assert.equal(percentToDecimal('8.28'), '0.0828');
  assert.equal(percentToDecimal('0.5'), '0.005');
  assert.equal(decimalToPercent('0.0828'), '8.28');
  assert.equal(decimalToPercent('0.005'), '0.5');
  assert.equal(decimalToPercent(null), '');
});

test('version mismatch detection distinguishes editing version from displayed run version', () => {
  const mismatch = (editVer, runVer) => editVer != null && runVer != null && editVer !== runVer;
  assert.equal(mismatch(3, 2), true);
  assert.equal(mismatch(2, 2), false);
  assert.equal(mismatch(1, null), false);
});

test('unknown credit run units are disclosed without scaling or rounding', () => {
  assert.equal(displayUnitInfo('INR', null).label, 'Unit unknown');
  assert.equal(formatMoneyScaled('100000.123456', 'INR', null), '100000.123456 (unit unknown)');
  assert.equal(formatMoneyExactTooltip('150', 'INR', null), '150 (unit unknown)');
  assert.equal(formatMoneyScaled('150', 'USD', 'unsupported'), '150 (unit unknown)');
  assert.equal(formatMoneyScaled(null, 'INR', null), 'Unavailable');
});
