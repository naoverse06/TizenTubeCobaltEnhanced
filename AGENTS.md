# TizenTube Cobalt Enhanced（TCE）の APK 開発

Android TV 用の非公式フォークです。`origin` は `naoverse06/TizenTubeCobaltEnhanced`、`upstream` は `reisxd/TizenTubeCobalt` です。このPCの編集元は従来どおり `TizenTubeCobalt/` です。隣の `../TizenTube/mods/` は JavaScript（JS）側の `TizenTubeEnhanced` に属します。両方に変更が及ぶ場合はそれぞれの指示と差分を確認します。

## ブランチ運用

- `main` は正式版の基準、`dev` は変更をまとめて検証するブランチです。コードや文書は作業ブランチで編集し、続きの作業ではそのブランチを維持します。
- 新規作業は対象リポジトリの `git status -sb`、`git remote -v`、`git branch -vv` を確認します。基準の指定がなければ `git fetch --no-tags --no-recurse-submodules origin dev` で更新した `origin/dev` から、目的に応じて `fix/…`、`feat/…`、`docs/…` などを作ります。別件の未コミット変更を混ぜず、作業後はそのブランチに残します。
- 本家の更新は `origin/dev` から作った同期用の作業ブランチに `upstream/main` を取り込みます。検証後の反映順は作業ブランチ → `dev` → `main` です。取り込み、反映、公開は依頼された範囲で行います。
- `main` と `dev` を保護し、直接のコミットや push は対象ブランチと操作を明示された場合に限ります。push はそのターンに「push」または「プッシュ」と依頼された場合だけ行い、送信先の指定がなければ `origin` を使います。
- 本家の更新確認はこのルートで `python -B tools/tce/upstream.py --fetch` を使えます。両方の参照を取得し、未コミットの作業を含めて同じファイルに変更がないか調べます。`--check` は手元の両方のコードをテストします。取得だけでは本家の変更はテスト対象に入りません。
- コミットは `type(scope): Description` 形式です。`feat` は機能追加、`fix` と `improve` は修正・改善、`chore`・`refactor`・`docs` は通常の変更履歴から除きます。英語の命令形で大文字から始め、末尾にピリオドを付けません。[隣の開発手順](../TizenTube/docs/commits.md) のツールを用意したら、ここで `node ../TizenTube/.github/tce/changelog.mjs --apk .` を使えます。本家由来の版やタグで TCE の初版を決めません。

## 変更する場所

[機能別の早見表と命名規則](docs/tce/development.md)、[ビルド](docs/tce/build.md)、[配布](docs/tce/releases.md) を必要に応じて参照します。

- 起動先は `cobalt/shell/android/shell_apk/AndroidManifest.xml.jinja2`、読み込みは `cobalt/android/apk/app/src/main/java/dev/cobalt/coat/CobaltActivity.java` の `finishInitialization` から追えます。
- `third_party/blink/renderer/core/tce_script.h` が配信URLと対象ページを定め、`dom/document.cc` の `Document::ImplicitClose` がJSを読み込み、別にHEADで接続を確認します。配信先を変える場合は両方と同じ `core/` 配下の `frame/csp/content_security_policy.cc`、隣の `mods/dev/cobalt.mjs` を確認します。許可先を一律に広げないでください。
- Androidとの連携は `third_party/blink/renderer/modules/cobalt/h5vcc_tizen_tube/` → `starboard/android/shared/base_starboard_bridge.cc` → `BaseStarboardBridge.java` です。公開済みJS・旧APKとの組み合わせにも注意します。
- 広告、SponsorBlock、設定画面、更新通知の変更は、まず隣のJSを確認します。JSだけならAPKを作り直さず、起動済みの開発版で試せます。隣の `mods/package.json` に `dev` がある環境で、`mods/` から `npm.cmd run dev -- <ADBの端末名>` を実行します。
- 画面の文言は、日本語で表示例を指定された場合も英語原文だけを編集します。JS は [隣の翻訳手順](../TizenTube/docs/translations.md) に従い、各言語の訳は Crowdin で管理します。Android 固有の文言は `cobalt/shell/android/java/res/values/strings.xml` を編集し、既存の各言語の訳を保持します。

## ビルドと検証

- GitHub Actions では [Test pull request](.github/workflows/tce-checks.yml) で軽量テストを実行します。`dev` からの下書き PR と [Release](.github/workflows/release.yml) の連携は[配布手順](docs/tce/releases.md)を参照します。本家と同期するときは、`27.lts` や `staging` 向けの自動処理が再び含まれていないか確認します。
- [軽量テスト](CONTRIBUTING.md#apk-を作り直す前の確認) は `python -B -m unittest discover -s tools/tce -v` と `node --test tools/tce/loader.test.mjs` です。Android の定義・翻訳と JS の読み込み処理を確認します。Java の実行、端末の表示、操作は別に検証します。
- 長時間の再ビルドを避けるため、まず既存のJSとAndroid連携APIで実現できるか確認します。APK側が必要な場合も、変更と検証に必要なCPUだけを差分ビルドします。専用WSLの `out/android-arm_devel` と `out/android-arm64_devel` は削除・初期化せず、失敗時もログと完了済みの処理を残します。
- このPCではWindows側を編集し、専用WSLのGNとNinjaで開発版を差分ビルドします。同期元は固定です。別のworktreeでは実行前に同期元を確認します。PowerShellで `$build = "$HOME\AppData\Local\TizenTubeCobalt"` を設定し、端末の対応CPUに合わせて次のどちらかを実行します。

| 対象 | コマンド | 出力 |
| --- | --- | --- |
| ARM 32ビット（`armeabi-v7a`、手元のGoogle TV Streamer 4K） | `& "$build\Build-Cobalt-32.cmd" --no-pause` | `out/android-arm_devel/apks/Cobalt.apk` |
| ARM 64ビット（`arm64-v8a`、このPCのTV仮想端末） | `& "$build\Build-Cobalt.cmd" --no-pause` | `out/android-arm64_devel/apks/Cobalt.apk` |

- 両方が必要なときだけ `& "$build\Build-Cobalt-Both.cmd" --no-pause` を使います。[一括処理](tools/tce/build_both.py) は32→64の順に実行し、一方が失敗・自動停止したらそこで終了します。既存ファイルの照合だけなら `python -B tools/tce/build_both.py --verify-only` が使えます。照合だけでは最新ソースからビルド済みとは判断できません。
- 共通のソースを使うため両CPUを同時にビルドしません。通常の起動ファイルは予定のコンパイルが200件以上、全工程が1,000件以上、履歴の欠落や依存関係の再同期などで自動停止します。停止時は原因と回避策を調べ、大規模ビルドが避けられない場合は見込みを伝え、ユーザーの明示的な了承がある場合だけ保護を解除します。
- 失敗・自動停止時は以前のAPKが残ります。終了コード・署名・対象CPUと生成物を照合します。Androidリソースを追加したときは対象の `BUILD.gn` の登録とAPK内の収録を確認します。
- ビルド成功、端末での起動、目的のJSの実行、リモコンでの動作を分けて報告します。文書だけの変更は参照先と差分を確認します。

## 配布方針

TCE のアプリ ID は `app.tizentube.cobalt.enhanced` です。開発版はデバッグ可能な開発署名版です。配布版と署名鍵が異なるため、同じ ID のまま上書きできません。更新先は `naoverse06/TizenTubeCobaltEnhanced` の GitHub Releases です。正式版のみが初期値で、`dev` の設定では先行版も対象です。配布の連携は初期状態では無効です。両リポジトリで連携を有効にして PC を配布モードで監視している間だけ、手動の `dev` 依頼と `dev` から `main` へのマージで配布できます。初版の既定値は `1.1.0` です。安定版の公開後は JS を配信し、両方の `dev` を履歴の上書きなしで公開済みの `main` に同期します。準備・テストでは `--publish` や自動起動の `-Publish` を使いません。公開作業は明示的な依頼がある場合に限ります。

先行版（`X.Y.Z-dev.N`）は同梱 JS のみを使い、安定版と通常の開発版の配信先は `https://naoverse06.github.io/TizenTubeEnhanced/v1/userScript.js` です。読み込み失敗時や8秒以内に開始できないときは `CobaltActivity.BundledScript` が APK 同梱版を読み込みます。このPCのビルドボタンは隣の `TizenTube/mods` で `node delivery/build.mjs` を実行し、WSL の `cobalt/android/tce-assets/` に生成物を置きます。APK 内の `assets/tce/` と JS の SHA-256 を照合します。

## このPCの専用スキル

必要なものだけ `$CODEX_HOME/skills/<名前>/SKILL.md`（既定は `~/.codex/skills` 配下）から参照します。

- APK・署名・WSLは `cobalt-android-build`、JSは `tizentube-js`、仮想端末・実機は `tizentube-tv-test`。
- 本家との差分は `tizentube-upstream`、独自配信とアプリ内更新は `tizentube-release`。現在の配信先、アプリID、署名鍵を準備作業で変更しないでください。
