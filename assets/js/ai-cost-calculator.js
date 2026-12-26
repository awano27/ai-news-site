/* VisionHub: AI API monthly cost calculator. Runs in the browser and in node; sends and stores nothing. */
(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) { module.exports = api; return; }
  root.AICostCalculator = api;
  function start() {
    document.querySelectorAll('[data-ai-cost-calculator]').forEach(api.mount);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var MILLION = 1000000;
  var UNITS = { '1000000': '100万', '1000': '1,000' };

  var FIELDS = [
    { key: 'inputTokens', label: '1回の入力トークン数' },
    { key: 'outputTokens', label: '1回の出力トークン数' },
    { key: 'runsPerDay', label: '1日の実行回数' },
    { key: 'daysPerMonth', label: '1か月の稼働日数', max: 31 },
    { key: 'retryRate', label: '再試行率' },
    { key: 'inputPrice', label: '入力の単価' },
    { key: 'outputPrice', label: '出力の単価' },
    { key: 'cacheShare', label: '入力のうちキャッシュから読む割合', max: 100 },
    { key: 'cachePrice', label: 'キャッシュ読み取りの単価', requiredIf: function (v) { return v.cacheShare > 0; }, blank: 0 },
    { key: 'exchangeRate', label: '為替レート', positive: true, optional: true, blank: null },
    { key: 'budget', label: '月の予算', positive: true, optional: true, blank: null }
  ];

  // Prices are USD per 1M tokens, read on the official page named in `url` on `checkedOn`.
  var PRESETS = [
    {
      id: 'claude-opus-5-5', name: 'Claude Opus 5.5', input: 4, output: 20, cache: 0.2, checkedOn: '2026-12-26',
      url: 'https://platform.claude.com/docs/en/about-claude/pricing', source: 'Anthropicの料金表',
      conditions: '標準処理、地域指定なし。入力が長くても単価は同じです。米国内処理の指定（1.1倍）、高速モード（入力8ドル、出力40ドル）、バッチ処理（半額）には使えません。'
    },
    {
      id: 'gpt-6-3-astra', name: 'GPT-6.3 Astra（1回の入力が27.2万トークン以下）', input: 8, output: 40, cache: 0.4, checkedOn: '2026-12-26',
      maxInputTokens: 272000,
      url: 'https://developers.openai.com/api/docs/pricing', source: 'OpenAIの料金表',
      conditions: '標準処理の短文料金。27.2万トークンの判定にはキャッシュ分も含みます。処理地域の指定（10%加算）、優先処理、バッチ処理（半額）には使えません。'
    },
    {
      id: 'gpt-6-3-astra-long', name: 'GPT-6.3 Astra（1回の入力が27.2万トークン超）', input: 16, output: 60, cache: 0.8, checkedOn: '2026-12-26',
      minInputTokens: 272001,
      url: 'https://developers.openai.com/api/docs/pricing', source: 'OpenAIの料金表',
      conditions: '標準処理の長文料金。超えた分だけでなく、そのリクエストの入力と出力すべてにかかる単価です。処理地域の指定（10%加算）、優先処理、バッチ処理には使えません。'
    },
    {
      id: 'gemini-4-carbon', name: 'Gemini 4 Carbon', input: 4, output: 20, cache: 0.2, checkedOn: '2026-12-26',
      url: 'https://aistudio.google.com/docs/pricing#gemini-4-carbon', source: 'Googleの料金表',
      conditions: '有料枠の標準処理。優先処理、バッチ処理とFlex処理（半額）には使えません。2027年1月12日からは、キャッシュへの書き込みに入力単価の1.25倍がかかると案内されています。'
    }
  ];

  function readNumber(raw) {
    if (typeof raw === 'number') return isFinite(raw) ? raw : NaN;
    var text = String(raw == null ? '' : raw).normalize('NFKC').replace(/\u2212/g, '-').trim();
    if (text === '') return null;
    if (/^-?\d{1,3}(,\d{3})+(\.\d+)?$/.test(text)) text = text.replace(/,/g, '');
    if (!/^-?(\d+\.?\d*|\.\d+)$/.test(text)) return NaN;
    var value = Number(text);
    return isFinite(value) ? value : NaN;
  }

  function fieldProblem(field, value, values) {
    var name = '「' + field.label + '」';
    if (value === null) {
      if (field.optional || (field.requiredIf && !field.requiredIf(values))) return '';
      return field.requiredIf
        ? name + 'が空欄です。キャッシュの割合が0%より大きいときは単価を入れてください。'
        : name + 'が空欄です。使わない場合は0を入れてください。';
    }
    if (isNaN(value)) return name + 'は数字だけで入れてください（例：1000、0.25）。';
    if (field.positive && value <= 0) return name + 'は0より大きい数にしてください。使わない場合は空欄にします。';
    if (value < 0) return name + 'は0以上の数にしてください。';
    if (field.max !== undefined && value > field.max) return name + 'は' + field.max + '以下にしてください。';
    return '';
  }

  /** Raw form strings in, numbers out. `errors` is non-empty exactly when `values` is null. */
  function parse(raw) {
    var values = {}, errors = [];
    FIELDS.forEach(function (field) { values[field.key] = readNumber(raw[field.key]); });
    FIELDS.forEach(function (field) {
      var message = fieldProblem(field, values[field.key], values);
      if (message) errors.push({ field: field.key, message: message });
      if (values[field.key] === null) values[field.key] = field.blank;
    });
    values.priceUnit = Number(raw.priceUnit);
    if (!UNITS[String(values.priceUnit)]) errors.push({ field: 'priceUnit', message: '「単価の単位」は100万トークンか1,000トークンを選んでください。' });
    values.budgetCurrency = raw.budgetCurrency === 'JPY' ? 'JPY' : 'USD';
    if (values.budget !== null && values.budgetCurrency === 'JPY' && values.exchangeRate === null) {
      errors.push({ field: 'exchangeRate', message: '予算を円で比べるときは「為替レート」も入れてください。' });
    }
    return { values: errors.length ? null : values, errors: errors };
  }

  /** Validated values in, unrounded USD amounts out. */
  function calculate(v) {
    var perToken = 1 / v.priceUnit;
    var baseRuns = v.runsPerDay * v.daysPerMonth;
    var retryRuns = baseRuns * v.retryRate / 100;
    var runs = baseRuns + retryRuns;
    var cachedPerRun = v.inputTokens * v.cacheShare / 100;
    function line(tokensPerRun, price) {
      return { tokens: tokensPerRun * runs, pricePerMillion: price * MILLION / v.priceUnit, usd: tokensPerRun * runs * price * perToken };
    }
    var lines = {
      freshInput: line(v.inputTokens - cachedPerRun, v.inputPrice),
      cachedInput: line(cachedPerRun, v.cachePrice),
      output: line(v.outputTokens, v.outputPrice)
    };
    var usd = lines.freshInput.usd + lines.cachedInput.usd + lines.output.usd;
    var result = {
      runs: { base: baseRuns, retry: retryRuns, total: runs },
      lines: lines,
      usd: usd,
      jpy: v.exchangeRate === null ? null : usd * v.exchangeRate,
      budget: null
    };
    if (v.budget !== null) {
      var budgetUsd = v.budgetCurrency === 'JPY' ? v.budget / v.exchangeRate : v.budget;
      var tolerance = budgetUsd * 1e-9;
      var usdPerDailyRun = v.runsPerDay > 0 ? usd / v.runsPerDay : 0;
      result.budget = {
        usd: budgetUsd,
        over: usd > budgetUsd + tolerance,
        differenceUsd: Math.abs(usd - budgetUsd),
        maxRunsPerDay: usdPerDailyRun > 0 ? Math.floor((budgetUsd + tolerance) / usdPerDailyRun) : null
      };
    }
    return result;
  }

  function estimate(raw) {
    var parsed = parse(raw);
    return { errors: parsed.errors, values: parsed.values, result: parsed.values && calculate(parsed.values) };
  }

  function presetWarning(preset, inputTokens) {
    if (preset.maxInputTokens !== undefined && inputTokens > preset.maxInputTokens) {
      return '1回の入力が' + formatCount(preset.maxInputTokens) + 'トークンを超えています。この単価は使えないので、長文用の料金を選んでください。';
    }
    if (preset.minInputTokens !== undefined && inputTokens < preset.minInputTokens) {
      return '1回の入力が' + formatCount(preset.minInputTokens - 1) + 'トークン以下です。長文用の単価は使われないので、27.2万トークン以下の料金を選んでください。';
    }
    return '';
  }

  // Rounding happens only here, never in calculate().
  function formatUsd(value) {
    var small = value > 0 && value < 0.01;
    return '$' + value.toLocaleString('en-US', small ? { maximumSignificantDigits: 2 } : { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function formatJpy(value) {
    if (value > 0 && value < 1) return '1円未満';
    return value.toLocaleString('en-US', { maximumFractionDigits: 0 }) + '円';
  }
  function formatPrice(value) { return '$' + value.toLocaleString('en-US', { maximumFractionDigits: 6 }); }
  function formatCount(value) { return value.toLocaleString('en-US', { maximumFractionDigits: 1 }); }

  function budgetText(result, currency, exchangeRate) {
    var b = result.budget;
    function money(usd) { return currency === 'JPY' ? formatJpy(usd * exchangeRate) : formatUsd(usd); }
    var text = b.over
      ? '予算' + money(b.usd) + 'を' + money(b.differenceUsd) + '超えます。'
      : '予算' + money(b.usd) + 'に収まります（残り' + money(b.differenceUsd) + '）。';
    if (b.maxRunsPerDay === null) return text;
    return text + (b.maxRunsPerDay === 0
      ? '同じ条件では1日1回でも予算を超えます。'
      : '同じ条件で予算内に収まる上限は1日' + formatCount(b.maxRunsPerDay) + '回です。');
  }

  function mount(root) {
    var doc = root.ownerDocument;
    var controls = {};
    root.querySelectorAll('[data-field]').forEach(function (el) { controls[el.dataset.field] = el; });
    var presetSelect = root.querySelector('[data-preset]');
    var presetNote = root.querySelector('[data-preset-note]');
    var status = root.querySelector('[data-status]');
    var errorList = root.querySelector('[data-errors]');
    var details = root.querySelector('[data-details]');
    var initial = read();

    function el(tag, text, parent) {
      var node = doc.createElement(tag);
      node.textContent = text;
      parent.appendChild(node);
      return node;
    }
    function read() {
      var raw = {};
      Object.keys(controls).forEach(function (key) { raw[key] = controls[key].value; });
      return raw;
    }
    function write(raw) {
      Object.keys(raw).forEach(function (key) { controls[key].value = raw[key]; });
    }
    function currentPreset() {
      return PRESETS.filter(function (p) { return p.id === presetSelect.value; })[0];
    }

    function showPreset(values) {
      var warning = root.querySelector('[data-warning]');
      warning.hidden = true;
      var preset = currentPreset();
      presetNote.textContent = '';
      if (!preset) {
        presetNote.textContent = '入っている単価は架空の値です。使うモデルの公式料金表を見て書き換えてください。';
        return;
      }
      var link = el('a', preset.source, presetNote);
      link.href = preset.url;
      el('span', '（' + preset.checkedOn + '確認）。' + preset.conditions, presetNote);
      warning.textContent = values ? presetWarning(preset, values.inputTokens) : '';
      warning.hidden = !warning.textContent;
    }

    function showErrors(errors) {
      errorList.textContent = '';
      FIELDS.concat([{ key: 'priceUnit' }]).forEach(function (field) {
        var control = controls[field.key];
        var slot = root.querySelector('[data-error-for="' + field.key + '"]');
        var found = errors.filter(function (e) { return e.field === field.key; })[0];
        if (found) control.setAttribute('aria-invalid', 'true'); else control.removeAttribute('aria-invalid');
        if (slot) slot.textContent = found ? found.message : '';
        if (!found) return;
        var link = el('a', found.message, el('li', '', errorList));
        link.href = '#' + control.id;
      });
      errorList.hidden = !errors.length;
    }

    function showResult(values, result) {
      var total = formatUsd(result.usd) + (result.jpy === null ? '' : '（' + formatJpy(result.jpy) + '）');
      status.textContent = '月額の見積もり　' + total;
      Object.keys(result.lines).forEach(function (key) {
        var line = result.lines[key], row = root.querySelector('[data-line="' + key + '"]');
        row.children[1].textContent = formatCount(line.tokens);
        row.children[2].textContent = formatPrice(line.pricePerMillion);
        row.children[3].textContent = formatUsd(line.usd);
      });
      root.querySelector('[data-total]').textContent = formatUsd(result.usd);
      root.querySelector('[data-runs]').textContent = '実行回数は' + formatCount(values.runsPerDay) + '回×' + formatCount(values.daysPerMonth) + '日＝' + formatCount(result.runs.base) + '回。再試行の' + formatCount(result.runs.retry) + '回を足して、月' + formatCount(result.runs.total) + '回で計算しました。';
      var budget = root.querySelector('[data-budget]');
      budget.hidden = !result.budget;
      budget.textContent = result.budget ? budgetText(result, values.budgetCurrency, values.exchangeRate) : '';
    }

    function update() {
      var outcome = estimate(read());
      showErrors(outcome.errors);
      showPreset(outcome.values);
      details.hidden = !outcome.result;
      if (outcome.result) showResult(outcome.values, outcome.result);
      else status.textContent = '計算できません。次の欄を直してください。';
    }

    PRESETS.forEach(function (preset) { el('option', preset.name, presetSelect).value = preset.id; });

    root.addEventListener('input', function (event) {
      if (event.target === presetSelect) return;
      if (/Price|priceUnit/.test(event.target.dataset.field || '')) presetSelect.value = '';
      update();
    });
    presetSelect.addEventListener('change', function () {
      var preset = currentPreset();
      if (preset) write({ priceUnit: String(MILLION), inputPrice: preset.input, outputPrice: preset.output, cachePrice: preset.cache });
      update();
    });
    root.querySelector('[data-reset]').addEventListener('click', function () {
      presetSelect.value = '';
      write(initial);
      update();
    });
    doc.querySelectorAll('[data-cost-example]').forEach(function (button) {
      button.addEventListener('click', function () {
        presetSelect.value = '';
        write(Object.assign({}, initial, JSON.parse(button.dataset.costExample)));
        update();
        status.focus();
      });
    });

    root.hidden = false;
    update();
  }

  return {
    FIELDS: FIELDS, PRESETS: PRESETS,
    parse: parse, calculate: calculate, estimate: estimate, presetWarning: presetWarning,
    formatUsd: formatUsd, formatJpy: formatJpy, budgetText: budgetText, mount: mount
  };
});
