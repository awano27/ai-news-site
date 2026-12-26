# 文の切り出しを同じ入力で比べる

要約の先頭にある1文を取り出すとき、「GPT-6.3 Astra」が「GPT-6」で切れました。その不具合を、修正前の処理、現行の処理、自分で書いた処理の3つで比べる一式です。

背景と結果の読み方は、[VisionHub AI実験室 第1回の記事](https://visionhub.jp/presentations/ai-lab-01-model-name-truncation.html)にあります。

## 必要なもの

- Python 3.10以上
- 追加のパッケージ、APIキー、ネット接続は不要です。通信するのは、最初にファイルを取得するときだけです。

## 1. ファイルを取得する

新しいフォルダーで実行します。

PowerShell

```powershell
New-Item -ItemType Directory ai-lab-01 | Out-Null
Set-Location ai-lab-01
foreach ($name in 'cases.json','legacy.py','current.py','starter.py','run.py') {
  Invoke-WebRequest "https://visionhub.jp/examples/ai-lab-01/$name" -OutFile $name
}
```

macOS / Linux のシェル

```sh
mkdir ai-lab-01 && cd ai-lab-01
for name in cases.json legacy.py current.py starter.py run.py; do
  curl -fsSO "https://visionhub.jp/examples/ai-lab-01/$name"
done
```

## 2. 修正前と現行を比べる

```sh
python run.py legacy current
```

最後の「合計」が次の値なら、記事と同じ結果です。

```text
[legacy]  合計  fix 0/7 / keep 7/7 / limit 1/5
[current] 合計  fix 7/7 / keep 7/7 / limit 0/5
```

実際の表示では、合計の前に1件ずつの合否と、不合格だった入力の期待値と出力が並びます。`legacy` を含めると不合格があるため、終了コードは1です。`python run.py current` だけなら0です。

| 分類 | 件数 | 意味 | 終了コードへの影響 |
|---|---|---|---|
| `fix` | 7 | 直す対象。旧処理が途中で切る入力 | あり |
| `keep` | 7 | 壊してはいけない挙動。旧処理でも正しく区切れる入力 | あり |
| `limit` | 5 | 現行処理でも期待どおりにならない入力 | なし |

終了コードは、0が `fix` と `keep` の全件合格、1が不合格あり、2が使い方またはデータの誤りです。

## 3. 自分の実装を試す

`starter.py` の `first_sentence` を書き換えます。配布時は旧処理と同じ動きです。

```sh
python run.py starter
```

手元の文を1件だけ試すこともできます。

```sh
python run.py legacy current --text "価格は1件0.12ドルです。上限があります。"
```

## ファイル

| ファイル | 内容 |
|---|---|
| `cases.json` | 入力と期待出力19件。1件は実際の日報データ、18件は架空の例 |
| `legacy.py` | 履歴から取り出した旧処理。教材用に関数へ切り出した |
| `current.py` | 現行処理の写し。リポジトリのテストで本体との一致を検査する |
| `starter.py` | 自分の実装を書く場所 |
| `run.py` | 実行、合否の判定、結果の保存 |
| `results.json` | `python run.py legacy current --json results.json` の実行結果 |
| `compare-agents.md` | コーディングエージェントを同じ条件で比べる手順。結果は未測定 |

## 合否の決め方

両端の空白と、末尾の文末記号（。！？.!?）を除いた文字列が期待出力と同じなら合格です。旧処理は文末記号を付けずに返すため、記号の有無だけで不合格にならないようにしました。

## 限界

- 19件は不具合と回帰を見つけるために選んだ入力です。合格数を、記事全体での正しさの割合として読むことはできません。
- `limit` の5件は、現行処理が期待どおりに返せません。そのうち `single-letter-ending` は旧処理のほうが正しく区切れます。
- 対象は、短い説明が空で、要約から1文を取り出す場合だけです。説明文がすでにある記事の検査や、上位記事カードの表示は含みません。
- 内容が事実かどうか、翻訳が正しいかどうかは調べません。
- この結果はVisionHubの処理のテストです。AI製品の性能を測ったものではありません。

## 確認した環境

2026-12-26、Windows 11（ビルド26300）、Python 3.10.20・3.11.15・3.13.14。macOSとLinuxでは実行していません。

## 利用条件

このリポジトリには、全体に適用するライセンスの指定がありません。手元で動かして確かめる以外の再配布や組み込みは、公開されていることだけを理由に許可されるものではありません。
