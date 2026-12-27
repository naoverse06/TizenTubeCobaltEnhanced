# GitHub Releases で APK を配布する

[開発版 APK のビルド](build.md)と配布用の署名は別の作業です。以下のコマンドは APK リポジトリのルートで実行します。

| 目的 | 使用する処理 | 影響 |
| --- | --- | --- |
| 次の版を試算する | `plan_release.py` | PC 内で計算し、`--save` のときだけ候補を保存 |
| 公開前に動作を確認する | `prepare_release.py` の通常実行 | 両 CPU 向けにビルドし、一時的なテスト鍵で署名 |
| 配布用 APK を準備する | `--distribution` | GitHub の履歴を照合し、配布鍵で署名 |
| 下書きを送信する | `--distribution --create-draft` | GitHub に両 APK と `notes.md` の内容を送信 |
| 公開後の結果を記録する | `--record-published` | GitHub の公開情報を読み、PC に照合結果を保存 |
| Actions からの依頼を読む | `release_worker.py --watch` | 新しい依頼を表示。ビルド・署名・配布はしない |
| 依頼に応じて配布する | `release_worker.py --watch --publish` | 検査に通った依頼の APK を作成・署名して公開 |

## GitHub Actions とこの PC を連携する

[Release](../../.github/workflows/release.yml) は GitHub の標準環境で両リポジトリのコミットを固定し、軽量テストと JS のビルドを行います。成功した依頼を [PC の監視ツール](../../tools/tce/release_worker.py) が外向きの GitHub API 通信で確認します。公開リポジトリに PC をランナー登録する必要はありません。PC は依頼の実行情報と成果物名に含めたコミット ID と JS の SHA-256 だけを読みます。アーカイブのダウンロードや受け取ったコマンドの実行は行いません。

### 普段の操作

1. 開発中は両方のリポジトリで、変更がある方の `dev` に作業内容を反映します。[Open a PR to main](../../.github/workflows/open_pull_request.yml) が `dev` → `main` の下書き PR を作ります。開いている PR はそのまま更新されます。
2. リリース直前に JS 側の [Crowdin pull and merge](https://github.com/naoverse06/TizenTubeEnhanced/blob/dev/.github/workflows/crowdin_pull.yml) を既定の `main`・`import-dev` のまま実行します。`dev` を選んでも取り込み先は `dev` です。検査と取り込みが終わるまで待ちます。訳に変更がない場合も先に進めます。
3. **先行版** は APK 側の **Release → Run workflow → dev** で依頼します。通常の `dev` 更新では配布しません。対象の修正・機能追加があれば `v1.1.0-dev.1`、`v1.1.0-dev.2` のように進みます。翻訳や文書の整理だけでは新しい版を発行しません。
4. **安定版** は準備が整った PR を **Ready for review → Create a merge commit** でマージします。変更が両方にある場合は JS 側、APK 側の順が目安です。両方の `main` が各 `dev` を含むまで待ち、最後のマージで自動的に依頼します。JS だけの変更にも対応します。通常の直接更新、スカッシュやリベースでのマージは配布の対象外です。
   初回は両方の `main` の先頭で、その後は前回の公開済み安定版から先の各マージで、同じリポジトリの `dev` からの PR を照合します。変更のない側に新たな PR は不要です。
5. Actions の成功は依頼の検査が完了したことを示します。PC 側で 32 → 64 ビットの差分ビルド、同梱 JS とソースの照合、配布署名、下書きの作成と再検査、公開の順に進みます。公開済みのタグと両 APK が一致すると PC に `published.json` が残ります。先行版は Pre-release とし、安定版だけを Latest にします。
6. **安定版の公開確認後**、PC が JS のコミット ID、同梱 JS の SHA-256、安定版のタグを [Pages 配信](https://github.com/naoverse06/TizenTubeEnhanced/blob/dev/docs/js-delivery.md) に渡します。配信先の検証まで成功すると同じフォルダに `pages.json` が残ります。先行版は APK 同梱 JS だけを実行し、Pages を更新しません。
7. 安定版の公開後に両方の `dev` を公開済みの `main` まで進めます。既に同期済みなら何もしません。履歴が分岐していれば強制更新せずに止まります。同期だけで新しい下書き PR や配布は始まりません。次の開発を始める前に最新の `origin/dev` を取得してください。

### 初回の準備と動作確認

- 配布無効のまま、まず APK 側、次に JS 側でワークフローを `dev` から `main` に **Create a merge commit** で反映します。両方の `dev` を残してください。JS 側の安定版の処理は APK の `main` にあるワークフローを呼び出します。両方のリポジトリが公開されていることが前提です。
- 両方の Actions の設定で GitHub Actions による PR 作成を許可し、Variables で `TCE_DRAFT_PRS=true` を設定します。最初から差分がある場合は **Open a PR to main** を `dev` で手動実行できます。Crowdin の有効化は [翻訳の設定](https://github.com/naoverse06/TizenTubeEnhanced/blob/dev/docs/translations.md) を参照してください。 自動作成された PR のテストが承認待ちになった場合は、内容を確認して **Approve workflows to run** を選択します。
- この PC の差分ビルド環境、両リポジトリの Node.js 依存関係、GitHub CLI と配布鍵の復元手順を確認します。PC のアカウントには両方の Actions、コード、PR の読み取りが必要です。配布時は両方の Variables の読み取り、Releases と `dev` 同期のための Contents 書き込み、JS 側の Actions 書き込みも必要です。ワークフロー自体の変更を反映する場合は Workflows 書き込みも確認します。鍵や PC の認証情報は Actions に登録しません。
- `python -B tools/tce/release_worker.py --preview dev` は現在の両コミットを使ったローカル試算です。未コミット変更は含みません。`python -B -m unittest discover -s tools/tce -v` では外部に接続せず、拒否する依頼と公開までの手順を模擬検証します。
- GitHub との接続を試す段階で、両方の Variables に `TCE_RELEASE_ENABLED=true` を設定します。**読み取り専用の監視**は `python -B tools/tce/release_worker.py --watch` です。実際の配布を開始するまではこのモードで依頼の表示だけを確認します。 PC はビルド前、署名前、下書き作成前、公開前、Pages 起動前、`dev` 同期前に両方の設定を確認します。片側でも無効または確認不能なら、その先には進みません。

### Windows サインイン時の自動起動

APK リポジトリから [登録スクリプト](../../tools/tce/worker_startup.ps1) を実行します。現在の Windows ユーザーのスタートアップにショートカットを作成します。通常の登録は読み取り専用です。

```powershell
.\tools\tce\worker_startup.ps1 -Action Install
.\tools\tce\worker_startup.ps1 -Action Status
```

- `Registered` と `ValidShortcut` が `True`、`Publish` が `False` なら読み取り専用です。次回サインインから起動します。すぐに起動するには、Windows の「ファイル名を指定して実行」で `shell:startup` を開き、`TizenTube Cobalt Enhanced - Release monitor` を起動します。
- PC の `origin/main` と `origin/dev` の両方に Release があるかを両リポジトリで確認します。反映されるまでは PC 内で待機します。反映後は Git の参照を最新にしてください。状態は `%LOCALAPPDATA%\TizenTubeCobalt\ReleaseWorker\monitor.log` に残ります。
- 監視ツールは登録時のコピーを使います。`ChangedSinceInstall` が 0 以外なら差分を確認して再登録してください。`-Action Remove` でこのショートカットと起動設定を削除できます。登録の変更や解除で旧設定の監視は次の確認時に終了します。進行中の配布は中断しません。 再登録後にすぐ起動すると、新しい監視は古い監視が終了するまで待ちます。同じ設定の二重起動は終了します。

### 実際に配布を始めるときだけ

`python -B tools/tce/release_worker.py --watch --publish` を APK 側で起動します。**以降に開始された対象の依頼は PC での再確認なしに公開されます。** 監視は 1 台だけで動かし、終了は Ctrl+C です。監視を起動してから GitHub で操作してください。監視の起動または Windows のスリープ復帰を検出した時点から、新しく開始した依頼だけを受け付けます。進行中の処理は継続します。既に終わった実行をやり直す場合は対象の両コミットを確認し、GitHub で **Re-run all jobs** を使います。

- 所有者本人が操作した成功済みの実行だけを受け付けます。署名前に作業ツリーと両コミットを確認します。必要な Git の履歴を取得しますが、ブランチを切り替えたり作業ファイルを上書きしたりしません。PC には確認済みの同じコードを用意してください。マージによるコミット ID の違いと、英語以外の既存の翻訳 JSON の更新は許容します。配布用 JS が GitHub の検査結果と一致しなければ署名しません。
- サインイン後も自動で配布する場合だけ、`.\tools\tce\worker_startup.ps1 -Action Install -Publish` で登録し直します。手動で起動した配布用の監視を終了してから切り替えます。`-Publish` を外して再登録すると読み取り専用に戻ります。
- `--publish` でもコンパイル 200 件以上または全 1,000 工程以上で止めます。依頼一覧の取得失敗時は 5 分後に再確認します。署名前にブランチの更新や依頼の再実行を検出した場合は、その依頼を飛ばして次を確認します。ビルド失敗時や署名後の異常時は監視を停止し、署名と公開は自動で再試行しません。
- APK 公開後に Pages だけが失敗したら、JS 側の実行結果を確認します。`published.json` は保持し、必要なら `plan.json` の `source.js` と `js_sha256` を使って JS だけを手動配信します。より新しい安定版がある場合は、その版を優先します。
- Pages の失敗時も `dev` 同期を試みます。同期に失敗した場合は権限と両方の履歴を確認します。同じ `main` の組み合わせで Release を再実行した場合、公開済みなら未完了の同期だけを行います。履歴が分岐しているときは、開発中の変更を残して `main` を `dev` に取り込んでから次の先行版を依頼します。

## 正式版と先行版のルール

APK はこのリポジトリの Releases に登録します。ブランチを更新しただけでは通知されません。次の番号は例です。

| 対象 | タグ | GitHub の「Pre-release」 | APK の versionName | versionCode |
| --- | --- | --- | --- | --- |
| dev の先行版 | `v1.1.0-dev.1` | オン | `1.1.0-dev.1` | 41 |
| dev の次の先行版 | `v1.1.0-dev.2` | オン | `1.1.0-dev.2` | 42 |
| main の正式版 | `v1.1.0` | オフ | `1.1.0` | 43 |

- 正式版は `vX.Y.Z`、先行版は `vX.Y.Z-dev.N` です。各番号に余分な先頭のゼロは付けず、N は 1 から始めます。タグと先行版の指定を合わせます。取り込むコミットが意図したブランチのものか、公開前に確認してください。
- 両版でアプリ ID `app.tizentube.cobalt.enhanced` と配布鍵を共通にし、バージョンと `versionCode` をともに増やします。同じリリースの32・64ビット版は同じ番号にします。古い版を修正して再配布する場合も、新しい版を作ります。
- 添付名は `TCE-<versionCode>-armeabi-v7a.apk` と `TCE-<versionCode>-arm64-v8a.apk` です。上の正式版の例なら `TCE-43-armeabi-v7a.apk` と `TCE-43-arm64-v8a.apk` です。下書きに両方を添付し、各ファイルが 512 MiB 以下で、GitHub の `digest` が手元の SHA-256 と一致することを確認してから公開します。
- [Android 側の更新処理](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/TceUpdater.java)では、[取得時の検査](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/TceApkDownloader.java)で容量と SHA-256 を、[APK の検査](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/TceApkVerifier.java)でアプリ ID、インストール済みアプリとの署名者の一致、版、CPU 別のライブラリを確認します。配布前に両 CPU で旧版からの更新、設定保持、許可拒否とキャンセルを確認してください。

## ビルドせずに次の版と変更履歴を確認する

JS リポジトリを隣の `../TizenTube` に置きます。初回は JS 側の `.github/tce` で `npm ci --ignore-scripts` を実行します。[版の計算](../../tools/tce/plan_release.py)はローカルで完結します。GitHub への接続、タグ作成、ビルド、署名は行いません。

```powershell
python -B tools/tce/plan_release.py --demo
python -B tools/tce/plan_release.py --channel dev
python -B tools/tce/plan_release.py --channel main --save
```

- `--demo` は架空の変更で先行版から正式版までを試算します。保存はできません。
- `--channel` は両リポジトリの現在のコミットを使います。ブランチは切り替えません。未コミットの変更は含みません。署名が途中で止まった場合を除き、対象のコミットがなければ候補を作りません。
- 初版の既定値は `1.1.0`、`versionCode` は `1` です。手動の初回試算だけ `--initial-version` と `--first-code` で変更できます。両 CPU で同じ番号を使います。本家由来の `v1.0.0` などのタグは維持します。先行版の署名前に対応する正式版のタグも検査します。既存タグと重なる場合は最初の先行版を出す前に版を決め直してください。
- JS と APK のうち変更幅の大きい方を使います。先行版で修正を重ねると `-dev.N` が増え、正式版ではこの末尾が外れます。
- リリースノートは `published.json` で公開を確認した版を基準にします。先行版では直近の公開版、正式版では前の公開済み正式版からの変更をまとめます。未公開のまま署名だけした版の変更も次の公開時に含まれます。公開記録がなければフォーク時点から集計します。
- 採番の基準はビルド用 PC の `out/tce-distribution/*/plan.json` です。最初の配布署名の前に版と `versionCode` を確保します。途中で止まった記録も保管し、PC 移行時に引き継いでください。本家のタグ、開発版、テスト署名版、試算しただけの番号は使いません。実際の配布準備では GitHub 上の版と下書きも照合します。
- `--save` は `out/tce-plans/` に候補ごとのフォルダを作り、`plan.json` と `notes.md` を保存します。保存先は実行時に表示されます。内容はコミットから生成されるため、公開前に確認してください。

## 公開せずに配布候補を検証する

[ビルド環境](build.md)を用意した Windows と専用 WSL で [準備ツール](../../tools/tce/prepare_release.py) を使います。**この手順から実際のビルドが始まります。** 次は手動で版を指定するリハーサルの例です。

```powershell
python -B tools/tce/prepare_release.py --version 0.0.1 --code 2
```

- `--version` と `--code` で手動指定した場合、下書き用の `notes.md` には版、版コード、両リポジトリのソースへのリンクが入ります。コミットからの変更履歴は付きません。
- 変更履歴を自動で入れる場合は `--version` と `--code` をまとめて `--plan <保存したplan.jsonのパス>` に置き換えます。コミット・版・履歴を再計算し、保存した候補と一致した場合だけビルドします。試算時の `notes.md` を手で編集しても反映されません。
- 既存の `build-cobalt.sh` に `--candidate <版> <番号>` の対応が必要です。32・64ビットを順番に差分ビルドし、大規模な再コンパイルの前に停止します。失敗時に前回の APK を流用しません。
- 既定では毎回使い捨てのテスト鍵で署名し、`out/tce-test/` 以下に2つの APK、`plan.json` と `notes.md` を作ります。署名、アプリ ID、版、CPU、同梱 JS、配置とサイズを照合します。実行ごとに鍵が変わるため、別々に作ったテスト版は上書きできません。配布や普段使いの端末へのインストールは避けてください。
- 既存の開発版 `Cobalt.apk` と別に、`out/android-<CPU>_devel/tce-version.json` を使う `//cobalt/android:tce_unsigned_apk` が `TceUnsigned.apk` を生成します。Android のデバッグ、プロファイリング、開発用の引数と DevTools を無効にします。ネイティブライブラリは開発版と共用しており、Cobalt の `gold` ビルドとは検査設定が異なります。正式配布前にこの差と長時間の再生を確認してください。

## 配布用の署名と下書き

配布を決めたときに限り、次の操作を使います。普段のビルドやブランチ更新では実行されません。

1. 両リポジトリを配布対象のコミットにそろえます。正式版は `main`、先行版は `dev` です。配布鍵のバックアップと復元手順を確認し、GitHub CLI を用意します。
2. `--distribution` を追加すると、両方の GitHub 上のコミット、未コミットの変更、既存タグ、配布済みの版と下書きを確認します。[署名処理](../../tools/tce/sign_distribution.ps1)で Windows の既存鍵と証明書を照合し、署名したファイルを `out/tce-distribution/` に保存します。秘密鍵を WSL や GitHub に送る必要はありません。
3. **実際に GitHub へ送信するときだけ** `--distribution` と `--create-draft` を併用します。指定のコミットに両 APK とソースへのリンクを添えた下書きを作り、GitHub 側の版区分、添付名、サイズ、SHA-256 を照合します。失敗した場合は残った下書きを確認してください。公開処理はありません。公開前に変更履歴と実機での更新結果を確認します。

**署名や検証が途中で止まった場合**　`plan.json` に `"reserved": true` が残っていれば未完了です。両 APK の検証と `notes.md` の保存が済むまでこの印は消えません。番号は再使用できず、`--reuse` と `--record-published` も使えません。直近の記録が未完了なら、同じチャンネルで `plan_release.py --channel <main または dev> --save` を実行すると、追加のコミットがなくても次の番号で候補を作れます。

**既に配布署名済みの場合**　下書きがまだなく、対象コミットも変わっていない場合に限り、`prepare_release.py` に `--reuse <配布署名済みのplan.json> --distribution --create-draft` を指定します。最新の署名済み APK 2 本を再検証し、同じフォルダの `notes.md` を下書きの本文として送ります。再ビルドや変更履歴の再計算は行いません。試算用の `out/tce-plans/` は使えません。

## 公開後の確認

GitHub で公開したら、両 CPU の添付、同梱 JS と APK のソースへのリンク、対象コミットと SHA-256 を確認します。続いて `python -B tools/tce/prepare_release.py --record-published <配布署名済みのplan.json>` で公開結果を照合します。GitHub では読み取りだけを行い、両 APK と公開情報が一致した場合に限り同じフォルダに `published.json` を保存します。これも `plan.json` と一緒に保管します。
