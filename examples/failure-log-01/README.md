# 公開に失敗した翌日も処理が止まる障害を再現する

公開に失敗したコミットが手元に残り、翌朝の開始処理が毎回そこで止まる。この障害を、使い捨てのGitリポジトリ3つで再現します。

経緯と採用した対策は、[AI開発で失敗した話 第1回の記事](https://visionhub.jp/presentations/failure-log-01-leftover-commit-deadlock.html)にあります。

## 必要なもの

- Python 3.10以上
- Git 2.28以上（`git init -b` を使うため）

追加のパッケージとAPIキーは不要です。通信するのは、最初にファイルを取得するときだけです。スクリプトは一時フォルダーの中だけで動き、手元のリポジトリやGitの設定は変更しません。

## 1. ファイルを取得する

PowerShell

```powershell
New-Item -ItemType Directory failure-log-01 | Out-Null
Set-Location failure-log-01
foreach ($name in 'reproduce.py','expected.json') {
  Invoke-WebRequest "https://visionhub.jp/examples/failure-log-01/$name" -OutFile $name
}
```

macOS / Linux のシェル

```sh
mkdir failure-log-01 && cd failure-log-01
for name in reproduce.py expected.json; do
  curl -fsSO "https://visionhub.jp/examples/failure-log-01/$name"
done
```

## 2. 実行する

```sh
python reproduce.py
```

Gitコマンドを何度も呼ぶため、確認したPCでは約40秒から1分半かかりました。最後に `expected.json と一致しました。` と表示され、終了コードが0なら、記事と同じ結果です。

| 方式 | 2日目と3日目の生成 | 共有側に届かない日別メモ | 人の変更と衝突したとき |
|---|---|---|---|
| `rebase` | 始まらない | 3日分すべて | 止まる |
| `theirs` | 始まる | なし | 共有側の変更を上書きして進む |
| `discard` | 始まる | 1日目の分 | 止まる |
| `rescue` | 始まる | なし | 止まる |

終了コードは、0が `expected.json` と一致、1が不一致、2がGitの不足など準備の失敗です。

## 再現している範囲

- 1日目は、手元で生成している間にクラウドの更新が割り込み、手元からの公開が失敗します。2日目以降は割り込みを起こしません。
- 手元のPCは、毎日同じ `latest.txt` を書き換え、その日だけの `notes-日付.txt` を1つ作ります。
- もう1つの場面では、人が書いたコミットを手元に残し、共有側でも同じ行を変えます。

## 限界

- 元の処理はPowerShellとPythonで書かれています。`reproduce.py` は、残ったコミットの扱いだけを短く書き直した教材です。元の処理そのものの検査は、リポジトリの `tests/test_daily_override_automation.py` にあります。
- 日付、ファイル名、本文は架空です。ニュースの収集、要約、ネットワーク障害は再現していません。
- 1日目の公開が失敗すること自体は、どの方式でも防いでいません。比べているのは、失敗した翌日の動きです。

## 確認した環境

2026-12-26、Windows 11（ビルド26300）、Python 3.10.20・3.11.15・3.13.14、Git 2.56.0.windows.4。macOSとLinuxでは実行していません。

## 利用条件

このリポジトリには、全体に適用するライセンスの指定がありません。手元で動かして確かめる以外の再配布や組み込みは、公開されていることだけを理由に許可されるものではありません。
