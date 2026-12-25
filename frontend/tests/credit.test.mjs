import assert from 'node:assert/strict';
import test from 'node:test';

// Exact decimal-string unit scaling & percentage conversion tests mirroring frontend/src/credit-api.ts
const UNIT_EXPONENT = {
  units: 0,
  thousands: 3,
  millions: 6,
  crores: 7,
  billions: 9,
};

function scaleDecimalString(raw, powerShift) {
  const s = raw.trim();
  const m = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(s);
  if (!m) return s;
  const [, sign, whole, frac = '', expStr = '0'] = m;
  const digits = (whole + frac).replace(/^0+/, '') || '0';
  if (digits === '0') return '0';
  const netExp = Number(expStr) - frac.length + powerShift;
  const totalDigits = digits.length + netExp;
  let out;
  if (totalDigits <= 0) {
    out = `0.${'0'.repeat(-totalDigits)}${digits}`;
  } else if (netExp >= 0) {
    out = `${digits}${'0'.repeat(netExp)}`;
  } else {
    out = `${digits.slice(0, totalDigits)}.${digits.slice(totalDigits)}`;
  }
  if (out.includes('.')) out = out.replace(/\.?0+$/, '');
  return `${sign === '-' ? '-' : ''}${out}`;
}

function formatMoneyScaled(raw, currency, amountUnit = 'units', digits = 2) {
  if (raw == null || raw.trim() === '') return 'Unavailable';
  const srcExp = UNIT_EXPONENT[amountUnit] ?? 0;
  const isInr = currency.toUpperCase() === 'INR';
  const targetExp = isInr ? 7 : 6;
  const scaled = scaleDecimalString(raw, srcExp - targetExp);
  const m = /^([+-]?)(\d+)(?:\.(\d*))?$/.exec(scaled);
  if (!m) return scaled;
  const [, sign, whole, frac = ''] = m;
  const padded = frac.padEnd(digits + 1, '0');
  const keep = padded.slice(0, digits);
  let mag = BigInt(whole + keep);
  if (Number(padded[digits] ?? '0') >= 5) mag += 1n;
  const factor = 10n ** BigInt(digits);
  const intStr = new Intl.NumberFormat(isInr ? 'en-IN' : 'en-US').format(mag / factor);
  const decStr = digits > 0 ? `.${String(mag % factor).padStart(digits, '0')}` : '';
  const neg = sign === '-' && mag !== 0n ? '−' : '';
  return `${neg}${isInr ? '₹' : `${currency.toUpperCase()} `}${intStr}${decStr}${isInr ? ' crore' : ' million'}`;
}

function percentToDecimal(raw) {
  const s = raw.trim();
  if (!s) return '';
  const m = /^([+-]?)(\d+)(?:\.(\d*))?$/.exec(s);
  if (!m) return s;
  const [, sign, whole, frac = ''] = m;
  const digits = whole + frac;
  const decimalPos = whole.length - 2;
  if (decimalPos > 0) {
    const out = digits.slice(0, decimalPos) + '.' + digits.slice(decimalPos);
    return `${sign}${out}`.replace(/\.?0+$/, '') || '0';
  }
  const zeros = '0'.repeat(-decimalPos);
  const out = `0.${zeros}${digits}`.replace(/0+$/, '').replace(/\.$/, '');
  return out === '0' ? '0' : `${sign}${out}`;
}

function decimalToPercent(raw) {
  if (raw == null || raw.trim() === '') return '';
  const m = /^([+-]?)(\d+)(?:\.(\d*))?$/.exec(raw.trim());
  if (!m) return raw;
  const [, sign, whole, frac = ''] = m;
  const padded = frac.padEnd(2, '0');
  const intPart = (whole + padded.slice(0, 2)).replace(/^0+(?=\d)/, '');
  const rem = padded.slice(2).replace(/0+$/, '');
  return `${sign}${intPart}${rem ? '.' + rem : ''}`;
}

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
