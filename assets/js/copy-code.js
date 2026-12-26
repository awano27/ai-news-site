// .command 内の pre に「コピー」ボタンを付ける。
document.querySelectorAll('.command > pre').forEach((block) => {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = 'コピー';
  button.setAttribute('aria-live', 'polite');
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(block.textContent);
      button.textContent = 'コピーしました';
    } catch {
      getSelection().selectAllChildren(block);
      button.textContent = '選択しました';
    }
    setTimeout(() => { button.textContent = 'コピー'; }, 2500);
  });
  block.before(button);
});
