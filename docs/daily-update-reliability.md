# VisionHub 日次レポートの運用

当日の公開状況は [最新版レポート](https://visionhub.jp/presentations/auto_daily_report.html) と [ニュース一覧](https://visionhub.jp/daily-news/) の日付と版で確認する。日付入りのURLは過去の各日を指す。トップの「日次レポート」は最新の公開済み日付へ移動する。スライドの更新時刻は独立している。

## 予定時刻と処理

| 日本時間 | 担当 | 公開内容・動作 |
| --- | --- | --- |
| 00:05 | [Daily Archive and Build](../.github/workflows/daily-archive.yml) | 従来形式のアーカイブと互換 API を検証し、データに変更があればコミットする。成功後、Pages が配信の要否を確認する。 |
| 05:53 | [Cloud Primary](../.github/workflows/auto-daily-report-cloud-fallback.yml) | GitHub Actions の標準 Linux ランナーで公開フィードを日本語に要約し、基本版を公開する。PC の起動やサインインは不要。 |
| 08:00 またはそれ以降のログオン時 | Windows タスク `visionhub-daily-news-override` | 専用クローンで main を同期し、Ollama を使って拡張版を作る。基本版がまだなければそのまま全体を生成する。 |
| 09:00 | [互換用 JSON](../.github/workflows/generate-daily-news-json.yml) | 従来の公開データから全件版と最新10日分を点検・再生成する。通常は差分が生じた場合だけコミットと Pages 公開を行う。 |
| 09:15 | [Pages](../.github/workflows/pages.yml) | main と配信中の版を確認し、差分や検証できない箇所があれば検査済みの版を配信する。 |
| 09:30 | [Safety Net](../.github/workflows/auto-daily-report-safety.yml) | 公開サイトに当日版があるかを検査する。未確認なら実行結果とジョブの要約にエラーを残す。 |
| 11:30、13:00 | Safety Net | 当日版が main にもない場合、起動漏れや一時障害に限り基本版の再実行を要求する。 |
| 毎時17分 | [Pages self-heal](../.github/workflows/pages-heal.yml) | 公開内容と main の差異、主要URLの異常を検査する。06:15から23:00未満の定期チェックでは、基本版の起動漏れも確認する。 |

いずれも起動予定。特に [GitHub Actions の schedule](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) は遅延や欠落があり得る。定期実行は `event=schedule` の作成時刻、手動実行は `event=workflow_dispatch` で区別する。実行成功後も公開サイトを確認する。

毎時チェックが当日より古い main を検知したときは、同じ Safety Net に公開サイトと最新の main を再確認させる。当日の Cloud Primary の公開実行も復旧予約もない場合に限り、基本版を1回要求できる。プレビューは公開実行に含めない。この1回も1日2回の復旧上限に含む。実行済みの失敗を再試行する判断は11:30と13:00の Safety Net が行う。Pages の配信だけが遅れている場合は、Cloud Primary 内のデプロイを含め、進行中の公開がなければ Pages の再デプロイを要求する。

## 基本版の実行環境

- [Qwen3-4B の公式 GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF) の Q4_K_M を [llama.cpp b13171](https://github.com/ggml-org/llama.cpp/releases/tag/b13171) で推論する。[起動スクリプト](../scripts/run_cloud_basic.sh) とワークフローでリビジョン、ファイル名、SHA-256 を固定。ダウンロードまたはキャッシュから復元して照合し、一致しなければ停止する。
- 推論は一時ランナー内の `127.0.0.1:18089` で行う。外部推論APIのキー、NVIDIA の本番設定、PC の保管庫は不要。公開リポジトリの標準 `ubuntu-24.04` ランナーでのみ実行する。main のキャッシュ利用量が 6.5 GB 未満と確認できた場合に約 2.5 GB のモデルを保存する。キャッシュを利用できない場合は照合付きで再取得する。
- JST 当日と前日の公開記事から、原文URL・出典・日時・説明がある候補を媒体ごとに順に最大12件選ぶ。直近7日に掲載した記事より未掲載の記事を優先する（[再掲の扱い](#再掲の扱い)）。見出しだけの入力は使わない。日本語の見出し・要約、URL、出典、最低3件かつ2媒体、除外率を検査する。モデルが出力した新しい数字、リンク、マークアップを含む基本版の原稿は再試行後も不適合なら除外する。検査通過は個別の事実を人手で照合したことを意味しない。
- 基本版に X 投稿は含まれない。拡張版はローカルで取得できた追加ニュース、GitHub、モデル、資金調達、選別済みの X 投稿を加える。基本版の記事を引き継ぐ場合は再要約を省き、記事ごとの `summary_model` と `quality.inherited_count` に記録する。ヘッドライン15枠のうち基本版の掲載分を確保し、残りを追加記事で埋め、全体を重要度順に並べる。X が0件でも追加の記事があれば拡張版になる。
- Windows の定期実行では Ollama の宛先を `127.0.0.1:11434` に固定する。保管庫のメモは読み出さない。選外の X 投稿はローカル診断にだけ詳細を残し、配信データには連番と除外理由のみ記録する。

## 情報源と選び方

取得先は [config.py](../src/auto_collect/config.py) の `EN_RSS_FEEDS` と `JP_RSS_FEEDS` に書く。`ai_filter: True` を付けた取得先は、見出しか説明文にAIの話題がある記事だけを残す。取得先自身の名前は話題とみなさない。AI専門の欄（TechCrunch AI、The Verge AI、ITmedia AI+）に付けると、チップの輸出規制などの関連記事まで落ちるため付けない。

- 発表元は OpenAI、Anthropic、Google（AI、DeepMind、Research）、Mistral AI、NVIDIA、GitHub、Sakana AI。Anthropic には RSS がないため、サイトマップで直近2日以内に更新されたページを新しい順に最大20ページ開き、ページに書かれた公開日で当日・前日の記事だけを残す。更新日時は古い記事の修正でも変わるので、公開日としては使わない。
- 論文は [Hugging Face Daily Papers](https://huggingface.co/papers) から、当日・前日に載った10票以上の上位5本。リンク先は arXiv、本文は著者の要旨。日付は Daily Papers への掲載日時を使う。出典名は arXiv とする。Hugging Face と書くと、モデルが論文の発表元と取り違える。
- GitHub は、過去30日に作られた AI 分野のリポジトリをスター数順に最大8件。所有者が組織、ライセンスが明確、説明文がある、の3つを条件とし、制限の回避やアカウント転売をうたうものは除く。スター数は購入できるため、これだけでは安全性を保証しない。

### 本文がない記事の補完

Hacker News や Hugging Face のブログは見出ししか届かない。説明文がない、40文字未満、または見出しと同じ場合に限り、記事ページを1回だけ開き、発行元が用意した紹介文（`og:description` など）を使う。

- サイト共通の宣伝文は使わない。登録済みの取得先は60文字以上、Hacker News のリンク先は100文字以上で、記事に固有の語を見出しと2語以上共有する紹介文だけを採用する（見出しに固有の語が1語しかないときは1語）。サイト名、企業名、一般的な語は数えない。
- Hugging Face ブログへの寄稿は、投稿した組織名を本文の先頭に添える。添えないと、モデルが Hugging Face の発表として要約する。
- 紹介文を使えない場合、登録済みの取得先に限り、本文の最初の1〜2段落を使う。Hacker News のリンク先には使わない。
- 取得に失敗しても処理は続く。本文を補えなかった記事は要約せず、`source_context_missing` として掲載対象から外す。
- Hacker News の記事は、公開可否を決める除外率の計算に含めない。検査に落ちた記事が載らない点は同じ。

### 再掲の扱い

モデルを呼び出す前に、ニュースは直近7日、GitHub リポジトリは直近30日の版に載った URL と照合する。

- 拡張版は、掲載済みの記事と GitHub リポジトリを候補から外す。当日の基本版から引き継ぐ記事は対象外で、すべて残す。
- 基本版は未掲載の記事を優先する。掲載済みの記事は、10件に満たない場合と出典が1媒体に偏った場合の不足分だけに使う。
- 外した件数は実行ログの `[Main] Repeats:` で確認できる。

## 処理時間の確認

Windows の実行ログにある `[Timing]` 行で各工程を比較できる。日付は実行日の日本時間で指定する。

```powershell
$day = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, "Tokyo Standard Time").ToString("yyyyMMdd")
Select-String -Path "logs/auto_collect/$day.log" -SimpleMatch "[Timing]"
```

- `seconds` は直前の計測点からの秒数、`total_seconds` は収集開始からの累計。モデルの起動確認は `provider` で分けて計る。Git の同期、コミット、Pages の配信待ちは含まない。タスク全体は `logs/run_daily_override.log` の開始と終了で確認する。
- `[Collection]` は公開情報の取得先ごとの秒数と件数。拡張版では Hacker News の処理と他の取得先の処理が重なるため、取得先ごとの秒数の合計と `collection` の所要時間は異なる。同じ取得先へのリクエスト間隔、統合する順序、件数の上限は維持する。
- `github` の `inputs` は候補数、`reviewed` は既存の確認済み原稿数、`requests` は再翻訳を含むモデル呼び出し数。通信層のリトライは別集計。Ollama は説明文だけを日本語にし、名前・URL・スター数・フォーク数・順位には取得時のデータを使う。数字やリンクなどの検査を通らない場合、応答内容の再試行は1回まで。
- `models` の `source_metrics` は Hugging Face の公開情報から直接表示した件数。モデルID・URLと取得時のダウンロード数・いいね数を照合し、分類が空なら空である旨を表示する。実際の説明文、未対応の分類、欠損した件数がある場合は通常の要約処理に戻す。未取得の件数をゼロとして表示しない。
- 最後に `quality` と `check_daily_publication` を確認する。処理件数は重複排除、掲載期間、品質検査の前後で異なる。候補数や配信待ちが異なる日の実行時間を比較する際は、各工程と入力件数を合わせて見る。

### GitHub リポジトリの要約を再利用する条件

専用 PC の定期実行だけが、拡張版の生成に `--reuse-repository-summaries` を付ける。基本版、外部の推論サービス、通常の手動実行では有効にしない。

- 公開リポジトリの名前と URL、説明文の全文、翻訳指示と再試行指示、出力形式、モデル名とモデル本体のダイジェストが一致した場合だけ日本語要約を再利用する。識別には SHA-256 を使用する。モデル本体の識別値はプロキシと転送を無効にした `127.0.0.1:11434/api/tags` で取得する。確認できないときは通常どおり翻訳する。
- 確認済み原稿を優先する。再利用する要約も日本語、文字数、リンク、数値などの検査を通す。スター数・フォーク数・順位は再計算する。`[Timing] github` の `reused` が保存分を採用した件数。
- 公開前の照合をすべて通過した後、掲載対象の要約・生成時刻・照合用ハッシュだけを `logs/auto_collect/github_summaries.json` に保存する。入力原文、URL、X 投稿、メモ、認証情報はこのファイルに書き込まない。Git と Pages の公開対象からも除外する。
- 保存上限は256件、256 KiB。有効期間は生成から7日未満で、利用しても延長しない。期限切れの要約は再利用せず、定期処理で当日版を確認する前に削除する。PC 停止中は次回の定期起動時に削除する。ファイルの破損や読み書きの失敗があっても、通常の翻訳・検査・公開は続ける。

## 公開・競合の扱い

1. JST の日付を実行開始時に確定する。既に同日版がある場合の自動置換は基本版から拡張版への移行のみ。移行時には基本版の正規化URLを全件含み、1件以上の新規URLが必要。先に完成した拡張版、従来版、編集確認版を同日の自動処理で巻き戻さない。
2. 日付別と最新の HTML、レポート JSON と API、ニュース一覧と [日次スナップショット](../public-pages/news/daily/)、検索、トップの表示を照合する。各版の識別子は `basic` と `extended`。従来版にラベルは付けない。
3. [公開対象一覧](../scripts/daily_report_paths.json) 内の変更だけをコミットする。公開直前にも main を再確認し、日付変更・品質不合格・無関係な変更を検知したら停止する。push の競合時は勝者を確認し、必要な場合だけ一度再適用して再検証する。強制 push は行わない。別の発行処理が先に完了すると `PUBLICATION_SUPERSEDED` を記録する。
4. Cloud Primary は [Pages](../.github/workflows/pages.yml) を `workflow_call` で直接呼び出す。生成時の対象日を渡し、ビルドと配信後の両方で日付と品質を検査する。Safety Net から起動したボットの push 後にも外部のイベントを待たずに進む。手動の preview と公開済み当日版を検知した定期実行ではデプロイを省略する。手動の publish は生成済みデータで再デプロイできる。通常の Windows からの push は main の更新を契機にデプロイする。Windows は本番の反映を60秒間隔で最大6回確認し、日付や版が異なる間は大きな検索データの再取得を省く。配信コミット、実行ID、日付は [publication-revision.json](https://visionhub.jp/publication-revision.json) に記録される。

5. 検索同期は日別保存、既存記事、スライドをまとめて扱う。基本版の生成後は完成した検索・トップページを検査する。Pages は配信するコミットから再構築し、独立して照合する。トップページ用の確認済み原稿は各版の初回生成時に反映する。
6. 互換用 JSON の push 起動は `public-pages/news/YYYY-MM-DD.json` と `YYYY-MM-DD_daily.json` の変更が対象。`input/day/*.txt` の更新だけでは起動しない。データが同じなら `generatedAt` は変えず、`version.json` の `sha` は元データの内容で決める。初回は識別子の移行が発生しうる。差分の公開中は自動復旧が重複して Pages を起動しない。

サイトマップは Pages が配信直前の HTML 一式から生成する。互換用 JSON のジョブはサイトマップをコミットしない。新しい作業環境でファイルを取得しただけで無関係なページの更新日が変わり、配信が重複するのを防ぐ。リポジトリのサイトマップはスライド公開などで更新するため、最新ニュースの掲載状況は [配信中のサイトマップ](https://visionhub.jp/sitemap.xml) で確認する。

### 掲載後に足す続報と数字の読み方

過去の版の本文と新着・続報の判定は変えない。`scripts/annotate_news.py` が `<!-- news-note:start -->` から `<!-- news-note:end -->` までの注記だけを入れ直し、[続報の一覧](../presentations/story-updates.html) と `public-pages/news/story_threads.json` を作る。日次処理では検索同期の後に実行し、失敗しても当日版の公開は続く。

- 当日の続報判定で変更点が記録された記事は自動で結ばれる。判定の参照範囲（7日）を超える続報は [story_threads.json](../config/story_threads.json) に、前後の掲載日とURL、変わったこと、確認日、出典と確認方法を書く。製品名が同じだけの記事、同じ発表の別媒体の記事は結ばない。
- 主要ニュースの数字は [number_readings.json](../config/number_readings.json) に書く。開けなかった資料は `access: unavailable` とし、主張の根拠に使わない。`verification.fingerprint` は原文を照合した人が `claim_fingerprint` で計算して記録する。
- 書き込む前に `python scripts/annotate_news.py --check` で対象数を確認できる。終了コード1なら、未反映か記録の誤りがある。日次処理では警告だけになるため、記録を直した日は手動でも実行する。`publish_daily_report.py` は、注記を除いた本文が公開済みの版と違うページがあると公開を止める。

### 週刊・月刊、期限、ツール記録の更新

週刊・月刊、カレンダー、ツール記録は日次処理に接続していない。人が元データを確かめてから手動で実行する。どれも通信せず、入力に誤りがあれば前回のページを残す。

- 週刊・月刊は `python scripts/build_digests.py --candidates 2026-W52` で候補を出し、`config/digests/` に編集データを書いて `python scripts/build_digests.py` を実行する。
- 変更・終了カレンダーは [service_changes.json](../config/service_changes.json) を直して `python scripts/build_service_changes.py` を実行する。「適用の確認が必要」と出た項目は、公式資料で状態を確かめる。
- ツールの利用記録は [tool_reviews.json](../config/tool_reviews.json) と [記録の書き方](tool-review-template.md) を使い、`python scripts/build_tool_reviews.py` を実行する。
- 最後に `node scripts/build-homepage-latest.js` を実行すると、トップの「ニュースの続き」が最新の確定版と近い期限に変わる。

### Pages が再配信を省く条件

アーカイブ成功後と Pages 単独の定期起動の初回に限り、ビルドの検査後に配信中の版を照合する。コミットと日付が取得した main と一致し、ホーム、日次記事、検索、品質、アーカイブ、主要 URL、互換 API 2本、旧ニュース一覧の版情報の確認に合格し、照合前後で配信の実行番号も変わらなければ、アップロードと再配信を省く。結果は Pages のビルドの実行概要に残る。照合不能時は通常の配信に進む。push、手動配信、失敗後の再実行、基本版や互換用 JSON から明示的に依頼された配信は従来どおり実行する。

旧ニュース一覧用の [public-pages/version.json](https://visionhub.jp/public-pages/version.json) は、Pages が公開用ファイルに実際の配信コミットと作成時刻を書き込む。リポジトリ内の同名ファイルはローカル表示用の初期値で、公開中のコミットは [publication-revision.json](https://visionhub.jp/publication-revision.json) で確認できる。従来形式のデータ自体の変更を示す `public-pages/news/version.json` とは用途が異なる。

## 確認と復旧

Windows 専用クローンで当日の状態を確認する。次のコマンドは生成や公開を行わない。

```powershell
$day = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, "Tokyo Standard Time").ToString("yyyy-MM-dd")
gh run list --workflow auto-daily-report-cloud-fallback.yml --limit 6
Get-ScheduledTaskInfo -TaskName visionhub-daily-news-override
python scripts/check_daily_publication.py --base-url https://visionhub.jp --date $day --require-quality --require-archive --check-urls
python -m src.auto_collect.provider_preflight --provider ollama --probe
```

- サイトを同期済みのローカル成果物と比較する場合は公開検査に `--root .` を加える。版を指定して確認する場合は `--edition basic` または `--edition extended` を加える。モデルへの短い疎通確認だけでは記事の品質や公開成功は判定できない。
- 公開サイトだけが古いときは Pages の実行結果と配信中コミットを確認する。main に正しい当日版があれば生成を繰り返さない。互換用 JSON のジョブが別の push と重なると、最新の main から一度だけ再生成する。ボットの push 後に配信だけが失敗した場合は、失敗したワークフローを再実行するか、互換用 JSON の手動実行で `redeploy` を有効にすれば、差分がなくても検査後に再配信できる。
- 基本版の失敗は Actions の `daily-quality-<run_id>-<attempt>` を参照する。起動・収集・品質の失敗理由は `daily_quality_YYYY-MM-DD.json`、疎通結果は `provider_preflight.json`、候補は `daily_candidate_YYYY-MM-DD.json`。処理段階によって存在するファイルは異なる。自動復旧は種類ごとに1日最大2回、間隔30分以上。実行中の重複、品質不良、ハッシュ不一致、原因不明の失敗には自動で再送しない。
- Windows はログオン後2分待機し、08:00 前には終了する。実行上限は1回90分、失敗後15分間隔で最大3回再試行。保留理由は専用クローンの `.git/daily-generation-hold-YYYY-MM-DD.txt`、ログは `logs/run_daily_override.log` と `logs/auto_collect/` に残る。PC が停止中または未ログオンの場合、拡張版は生成できない。連続した X 欠落は検証済み基本版では警告、拡張版や旧版ではエラーになる。

公開せずにクラウドの推論を確認するには次のコマンドを使う。当日版の公開後は品質検査までで終了し、公開前はレンダリングと公開検査まで行う。

```powershell
gh workflow run auto-daily-report-cloud-fallback.yml --ref main -f mode=preview
```

当日版が未公開で、既存のジョブが実行中ではなく、原因を解消して公開が承認されている場合の復旧コマンドは以下のとおり。実行後に上記の公開検査を行う。

```powershell
gh workflow run auto-daily-report-cloud-fallback.yml --ref main -f mode=publish
```

拡張版の手動復旧は専用クローンで `.\scripts\run_daily_override.bat` を実行する。これは生成、コミット、公開を伴う。設定と品質上の問題を解消してから使用する。当日拡張版が有効なら再生成を省略する。
