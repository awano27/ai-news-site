const {test} = require('node:test'), assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const file = path.join(__dirname, '../assets/js/ai-cost-calculator.js');
const calc = require(file);
const page = fs.readFileSync(path.join(__dirname, '../presentations/hubs/ai-model-comparison-2026.html'), 'utf8');

const base = {
  inputTokens: '1000', outputTokens: '500', runsPerDay: '10', daysPerMonth: '20', retryRate: '0',
  inputPrice: '2', outputPrice: '8', priceUnit: '1000000', cacheShare: '0', cachePrice: '',
  exchangeRate: '150', budget: '', budgetCurrency: 'USD'
};
const run = (change = {}) => calc.estimate({...base, ...change});
const usd = change => { const r = run(change); assert.deepEqual(r.errors, []); return r.result.usd; };
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} != ${expected}`);
const fields = change => { const r = run(change); assert.equal(r.result, null); return r.errors.map(e => e.field); };

test('reference case is $1.20 and 180 yen', () => {
  const {result} = run();
  near(result.usd, 1.2);
  near(result.jpy, 180);
  assert.equal(calc.formatUsd(result.usd), '$1.20');
  assert.equal(calc.formatJpy(result.jpy), '180円');
});

test('price per 1,000 tokens gives the same amount as the matching price per million', () => {
  near(usd({inputPrice: '0.002', outputPrice: '0.008', priceUnit: '1000'}), 1.2);
  near(usd({priceUnit: '1000'}), 1200);
  assert.deepEqual(fields({priceUnit: '100'}), ['priceUnit']);
});

test('cached input replaces ordinary input instead of being added to it', () => {
  near(usd({cacheShare: '0', cachePrice: '0.2'}), 1.2);
  near(usd({cacheShare: '100', cachePrice: '0.2'}), 0.04 + 0.8);
  const {result} = run({cacheShare: '25', cachePrice: '0.2'});
  near(result.lines.freshInput.tokens, 150000);
  near(result.lines.cachedInput.tokens, 50000);
  near(result.usd, 0.3 + 0.01 + 0.8);
  near(usd({cacheShare: '25', cachePrice: '2'}), 1.2);
});

test('retries repeat the whole request', () => {
  const {result} = run({retryRate: '10'});
  near(result.runs.total, 220);
  near(result.usd, 1.32);
  near(usd({retryRate: '100'}), 2.4);
});

test('zero usage costs zero', () => {
  for (const key of ['runsPerDay', 'daysPerMonth']) near(usd({[key]: '0'}), 0);
  near(usd({inputTokens: '0', outputTokens: '0'}), 0);
  near(usd({inputTokens: '0'}), 0.8);
  assert.equal(calc.formatUsd(0), '$0.00');
  assert.equal(run({runsPerDay: '0', budget: '5'}).result.budget.maxRunsPerDay, null);
});

test('blank, negative and non-numeric required fields return no result and name the field', () => {
  for (const key of ['inputTokens', 'outputTokens', 'runsPerDay', 'daysPerMonth', 'retryRate', 'inputPrice', 'outputPrice', 'cacheShare']) {
    const label = calc.FIELDS.find(f => f.key === key).label;
    for (const bad of ['', '   ', '-1', '−1', 'abc', '1,5', '$2', '1e999', 'Infinity']) {
      assert.deepEqual(fields({[key]: bad}), [key], `${key}=${bad}`);
      assert.ok(run({[key]: bad}).errors[0].message.includes(label));
    }
  }
  assert.deepEqual(fields({inputTokens: '', outputPrice: '-3'}), ['inputTokens', 'outputPrice']);
});

test('cache price is needed only when something is read from the cache', () => {
  assert.deepEqual(run({cacheShare: '0', cachePrice: ''}).errors, []);
  assert.deepEqual(fields({cacheShare: '10', cachePrice: ''}), ['cachePrice']);
  assert.deepEqual(fields({cacheShare: '0', cachePrice: '-1'}), ['cachePrice']);
});

test('limits: cache share up to 100%, days up to 31', () => {
  assert.deepEqual(fields({cacheShare: '101', cachePrice: '1'}), ['cacheShare']);
  assert.deepEqual(fields({daysPerMonth: '32'}), ['daysPerMonth']);
  assert.deepEqual(run({daysPerMonth: '31'}).errors, []);
});

test('thousands separators and full-width digits are read as numbers', () => {
  near(usd({inputTokens: '1,000', outputTokens: '５００'}), 1.2);
});

test('exchange rate and budget are optional but must be positive', () => {
  const {result} = run({exchangeRate: '', budget: ''});
  assert.equal(result.jpy, null);
  assert.equal(result.budget, null);
  assert.deepEqual(fields({exchangeRate: '0'}), ['exchangeRate']);
  assert.deepEqual(fields({budget: '-5'}), ['budget']);
  assert.deepEqual(fields({budget: '180', budgetCurrency: 'JPY', exchangeRate: ''}), ['exchangeRate']);
});

test('budget: exact match fits, and the daily limit is the last count that fits', () => {
  assert.equal(run({budget: '1.2'}).result.budget.over, false);
  assert.equal(run({budget: '180', budgetCurrency: 'JPY'}).result.budget.over, false);
  assert.equal(run({budget: '1.2'}).result.budget.maxRunsPerDay, 10);
  assert.equal(run({budget: '1.19'}).result.budget.over, true);
  const max = run({budget: '1'}).result.budget.maxRunsPerDay;
  assert.ok(usd({runsPerDay: String(max)}) <= 1 && usd({runsPerDay: String(max + 1)}) > 1);
});

test('rounding is applied to the display only', () => {
  const {result} = run({inputTokens: '1', outputTokens: '1', runsPerDay: '1', daysPerMonth: '1', exchangeRate: ''});
  near(result.usd, 0.00001);
  assert.equal(calc.formatUsd(result.usd), '$0.00001');
  assert.equal(calc.formatUsd(0.0149), '$0.01');
  assert.equal(calc.formatUsd(1234.567), '$1,234.57');
  assert.equal(calc.formatJpy(0.4), '1円未満');
  const third = run({inputTokens: '3335', outputTokens: '833.75', runsPerDay: '1', daysPerMonth: '1', cacheShare: '50', cachePrice: '2'}).result;
  assert.deepEqual(Object.values(third.lines).map(l => calc.formatUsd(l.usd)), ['$0.0033', '$0.0033', '$0.0067']);
  assert.equal(calc.formatUsd(third.usd), '$0.01');
  near(third.usd, 0.01334);
});

test('preset warns when the request length does not match its price tier', () => {
  const preset = id => calc.PRESETS.find(p => p.id === id);
  assert.equal(calc.presetWarning(preset('gpt-6-3-astra'), 272000), '');
  assert.match(calc.presetWarning(preset('gpt-6-3-astra'), 272001), /長文用/);
  assert.match(calc.presetWarning(preset('gpt-6-3-astra-long'), 272000), /272,000/);
  assert.equal(calc.presetWarning(preset('gpt-6-3-astra-long'), 272001), '');
  assert.equal(calc.presetWarning(preset('claude-opus-5-5'), 900000), '');
});

test('presets match the price table on the page and carry their source', () => {
  const table = page.slice(page.indexOf('id="pricing"'), page.indexOf('id="calculator"'));
  const rows = [...table.matchAll(/<tr><th><a href="([^"]+)">([^<]+)<\/a><\/th><td>\$([\d.]+)<\/td><td>\$([\d.]+)<\/td>/g)];
  assert.equal(rows.length, 3);
  for (const [, url, name, input, output] of rows) {
    const preset = calc.PRESETS.find(p => p.name.startsWith(name));
    assert.deepEqual([preset.url, preset.input, preset.output], [url, Number(input), Number(output)]);
  }
  for (const p of calc.PRESETS) {
    assert.match(p.url, /^https:\/\/(platform\.claude\.com|developers\.openai\.com|aistudio\.google\.com)\//);
    assert.match(p.checkedOn, /^\d{4}-\d{2}-\d{2}$/);
    assert.ok(p.conditions && rows.some(r => p.name.startsWith(r[2])));
  }
});

test('worked example amounts on the page come from the calculator', () => {
  const example = {...base, ...JSON.parse(page.match(/data-cost-example='([^']+)'/)[1])};
  const recipe = page.slice(page.indexOf('id="cost-recipe"'), page.indexOf('id="coding"'));
  const first = calc.estimate(example).result;
  assert.equal(calc.formatUsd(first.usd), '$13.07');
  assert.equal(calc.formatJpy(first.jpy), '1,960円');
  assert.ok(recipe.includes('月13.07ドル（1,960円）で、予算を3.07ドル超えます'));
  assert.equal(calc.formatUsd(first.budget.differenceUsd), '$3.07');
  assert.equal(first.budget.maxRunsPerDay, 38);
  const options = [{runsPerDay: '38'}, {cacheShare: '60', cachePrice: '0.2'}, {outputTokens: '300'}]
    .map(change => calc.formatUsd(calc.estimate({...example, ...change}).result.usd));
  assert.deepEqual([...recipe.matchAll(/<td>(\$[\d.]+)<\/td>/g)].map(m => m[1]), options);
});

test('calculator has no way to send or store values, and the page loads analytics once', () => {
  const code = fs.readFileSync(file, 'utf8');
  assert.doesNotMatch(code, /fetch|XMLHttpRequest|sendBeacon|WebSocket|EventSource|localStorage|sessionStorage|indexedDB|document\.cookie|gtag|dataLayer|history\.|location/);
  const block = page.slice(page.indexOf('id="calculator"'), page.indexOf('id="cost-recipe"'));
  assert.doesNotMatch(block, /<form|\sname=/);
  assert.equal(page.match(/assets\/js\/analytics\.js/g).length, 1);
});
