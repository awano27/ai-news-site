(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const groups = [
    ['企業', [
      ['all','すべて', /./, '今週の動きから、これまでに扱ったテーマまで。'],
      ['openai','OpenAI', /open\s?ai|gpt|codex|\bsora\b/i, 'GPTの更新、ChatGPTの機能、Codexによる開発支援を追います。'],
      ['anthropic','Anthropic', /anthropic|claude/i, 'Claudeのモデルと、それを使う開発・業務ツールの変化を追います。'],
      ['google','Google', /google|deepmind|gemini|notebooklm|synthid|gemma|\bveo\b/i, 'Geminiの進化と、検索・業務・コンテンツ制作への広がりを追います。'],
      ['xai','xAI', /\bxai\b|grok/i, 'Grokの各世代と音声・画像への応用をたどります。']
    ]],
    ['モデル・製品', [
      ['gpt','GPT・ChatGPT', /gpt/i, '世代ごとの違いと、ChatGPTで使える機能の変化を読み比べます。'],
      ['codex','Codex', /codex/i, '開発作業をどこまで任せられるか、各時期の使い方を比較します。'],
      ['claude','Claude', /claude/i, 'モデルやプランの変化と、開発や日常業務での利用例をたどります。'],
      ['claude-code','Claude Code', /claude[\s-]*code/i, 'コードの作成からレビューまで、開発者とAIの役割分担に注目します。'],
      ['gemini','Gemini', /gemini/i, 'モデルの更新が、実際のアプリや仕事の手順にどう反映されたかを追います。'],
      ['deepseek','DeepSeek', /deepseek/i, 'モデルの特徴と公開条件がどう変わってきたかを読み比べます。']
    ]],
    ['技術', [
      ['agents','AIエージェント', /エージェント|agents?/i, 'AIに作業を任せる仕組みと、人が確認する場面に注目します。'],
      ['video','動画・映像', /動画|映像|video|\bsora\b|\bveo\b/i, '動画を作る技術と、映像を読み取る技術の両方をたどります。'],
      ['voice','音声', /音声|voice|audio|speech|読み上げ/i, '文字起こし、読み上げ、リアルタイムの対話を扱った図解です。']
    ]],
    ['論点', [['pace', '開発ペース・規制', /速度制限|共通の上限|上限を置く|事前学習|一時停止|規制|立法|法案|ガバナンス|自己改善|RSI|重み公開|超知能/i, 'AIの開発をどこで止め、誰がルールを決めるか。各社の提案と報道をたどります。']]]
  ];
  const el = (tag, value) => {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    return node;
  };
  const topics = new Map();
  let active, rows, shown, month;
  function append() {
    const start = shown;
    const block = document.createDocumentFragment();
    for (const item of rows.slice(start, start + 20)) {
      const key = item.date.slice(0, 7);
      if (key !== month) {
        month = key;
        block.append(el('h3', key.slice(0,4) + '年' + Number(key.slice(5)) + '月'));
      }
      const article = el('article');
      const stamp = el('time', item.date);
      stamp.dateTime = item.date;
      const link = el('a', item.title);
      link.href = 'day_slides/' + item.file;
      link.dataset.cta = 'topic-slide';
      article.append(stamp, link);
      if (item.description && item.description !== item.title) article.append(el('p', item.description));
      block.append(article);
      shown++;
    }
    $('timeline').append(block);
    $('more').hidden = shown === rows.length;
    $('more').textContent = '次の' + Math.min(rows.length - shown,20) + '件を表示';
    $('count').textContent = rows.length + '件中' + shown + '件を表示' +
      (rows.length ? '　' + active.items.at(-1).date + ' 〜 ' + active.items[0].date : '');
    if (start) $('timeline').querySelectorAll('article a')[start]?.focus({preventScroll:true});
  }
  function render() {
    const params = new URLSearchParams(location.search);
    active = topics.get(params.get('topic')) || topics.get('all');
    const oldest = params.get('order') === 'asc';
    $('order').value = oldest ? 'asc' : 'desc';
    for (const [key, topic] of topics) {
      topic.link.href = '?topic=' + key + (oldest ? '&order=asc' : '');
      if (active === topic) topic.link.setAttribute('aria-current','page');
      else topic.link.removeAttribute('aria-current');
    }
    const title = active === topics.get('all') ? 'すべての図解' : active.name;
    $('subject').textContent = title;
    document.title = title + '｜AIの変化を追う年表 | VisionHub';
    $('intro').textContent = active.note;
    $('timeline').replaceChildren();
    rows = oldest ? [...active.items].reverse() : active.items;
    shown = 0;
    month = '';
    append();
  }
  async function load() {
    const response = await fetch('day_slides/meta_index.json');
    if (!response.ok) throw Error();
    const {issues} = await response.json();
    const valid = issues.filter(i => typeof i.title === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(i.date)
      && i.file === 'day_slide_' + i.date.replaceAll('-', '_') + '.html');
    if (!valid.length) throw Error();
    valid.sort((a,b) => b.date.localeCompare(a.date));
    for (const [label, filters] of groups) {
      const group = el('div');
      const list = el('section');
      group.append(el('h2', label), list);
      for (const [key,name,pattern,note] of filters) {
        const items = valid.filter(i => pattern.test(i.title.normalize('NFKC')));
        if (!items.length) continue;
        const link = el('a', name);
        link.append(el('span', items.length + '件'));
        link.addEventListener('click', e => {
          if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button) return;
          e.preventDefault();
          history.pushState({}, '', link.href);
          render();
          if (matchMedia('(max-width:760px)').matches) $('subject').scrollIntoView({block:'nearest'});
        });
        topics.set(key, {link,name,note,items});
        list.append(link);
      }
      $('filters').append(group);
    }
    $('order').onchange = () => {
      const url = new URL(active.link.href);
      url.searchParams.set('order', $('order').value);
      history.pushState({}, '', url);
      render();
    };
    $('more').onclick = append;
    window.addEventListener('popstate', render);
    render();
  }
  load().catch(() => {
    $('count').textContent = '年表を取得できませんでした。';
    const link = el('a','図解一覧を開く');
    link.href = 'day_slides_index.html';
    $('count').append(link);
    $('order').hidden = true;
  });
})();