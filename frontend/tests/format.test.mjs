import test from 'node:test';
import assert from 'node:assert/strict';
import {
  formatDecimal,
  formatExactAmount,
  formatRatio,
} from '../src/format.ts';

test('display rounding preserves arbitrarily large exact decimal amounts', () => {
  assert.equal(formatDecimal('1629900000000', 7, 0), '1,62,990');
  assert.equal(
    formatDecimal('12345678901234567890.0001', 0, 4),
    '1,23,45,67,89,01,23,45,67,890.0001'
  );
  assert.equal(formatDecimal('-25000000', 7, 1), '−2.5');
  assert.equal(formatDecimal('1.25E+7', 7, 2), '1.25');
  assert.equal(formatDecimal(null, 7, 0), '—');
  assert.equal(formatDecimal('0', 7, 0), '0');
});

test('evidence displays exact normalized decimals with currency-appropriate grouping', () => {
  assert.equal(
    formatExactAmount('1629900000000.0070', 'INR'),
    '16,29,90,00,00,000.0070'
  );
  assert.equal(formatExactAmount('-1234567.890', 'USD'), '−1,234,567.890');
  assert.equal(formatExactAmount('1.25E-4', 'INR'), '0.000125');
  assert.equal(formatExactAmount(null, 'INR'), '—');
});

test('fractional backend profitability ratios display in percent units', () => {
  assert.equal(formatRatio('0.1641204981899999999999', 'percent'), '16.41%');
  assert.equal(formatRatio('-0.024', 'percent'), '−2.40%');
  assert.equal(formatRatio('2.2660210035', 'ratio'), '2.27×');
  assert.equal(formatRatio(null, 'percent'), '—');
});
