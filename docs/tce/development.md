# Android 側の開発ガイド

[参加手順と PC での検査](../../CONTRIBUTING.md)から始めます。画面や再生機能の多くは [JavaScript 側の開発ガイド](https://github.com/naoverse06/TizenTubeEnhanced/blob/dev/docs/development.md)で探せます。

## 機能別の早見表

| 変更したいこと | 主なファイル | 確認すること |
| --- | --- | --- |
| 起動時に開くページ | [マニフェスト](../../cobalt/shell/android/shell_apk/AndroidManifest.xml.jinja2) の `cobalt.APP_URL`、[BaseCobaltActivity](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/BaseCobaltActivity.java)、[CobaltActivity](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/CobaltActivity.java) | 起動と再開、キャストからの起動 |
| JS の取得と同梱版への切り替え | [対象 URL](../../third_party/blink/renderer/core/tce_script.h)、[読み込み](../../third_party/blink/renderer/core/dom/document.cc)、[許可条件](../../third_party/blink/renderer/core/frame/csp/content_security_policy.cc) | [読み込みテスト](../../tools/tce/loader.test.mjs)とテレビでの起動 |
| アプリ名、アイコン、バナー | [tce_app_name](../../cobalt/shell/android/java/res/values/strings.xml)、[tce_icon.xml](../../cobalt/shell/android/java/res/mipmap/tce_icon.xml)、[tce_banner.xml](../../cobalt/shell/android/java/res/drawable/tce_banner.xml) | [リソース登録](../../cobalt/shell/android/BUILD.gn)、APK の収録内容とホーム画面 |
| アプリ ID、同梱ファイル、開発版と配布候補の切り替え | [cobalt/android/BUILD.gn](../../cobalt/android/BUILD.gn) | [Android 設定のテスト](../../tools/tce/test_android.py)とビルド後の APK |
| APK の取得、検証、インストール | [TceUpdater](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/TceUpdater.java) → [TceApkDownloader](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/TceApkDownloader.java) → [TceApkVerifier](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/TceApkVerifier.java)、[共有対象](../../cobalt/shell/android/java/res/xml/tce_file_paths.xml)、[日本語の更新エラー](../../cobalt/shell/android/java/res/values-ja/strings.xml) | [TceUpdaterTest](../../cobalt/android/apk/app/src/test/java/dev/cobalt/coat/TceUpdaterTest.java)と端末での許可・キャンセル・再試行 |
| キャストの受付 | [DIALServer](../../cobalt/android/apk/app/src/main/java/dev/cobalt/dial/DIALServer.java) の `DIAL_PORT` とマニフェストの起動 URL | 本家と併用するため、両方で TCP 8013 を使用 |
| ビルドと版の管理 | [両 CPU のビルド](../../tools/tce/build_both.py)、[採番](../../tools/tce/plan_release.py)、[配布準備](../../tools/tce/prepare_release.py) | [ビルド保護](../../tools/tce/test_build_both.py)・[配布計画のテスト](../../tools/tce/test_release.py) |

Java の `TceUpdaterTest` は [`//cobalt/android:cobalt_coat_junit_tests`](../../cobalt/android/BUILD.gn) に登録されています。上記の Python と Node.js の検査とは別に、Robolectric で Android の動作を確認します。

## アプリが起動してから JS が動くまで

1. `BaseCobaltActivity.constructArgs()` が起動引数を組み立てます。`CobaltActivity.finishInitialization()` が `initializeJavaBridge()` で Android との連携を登録し、`loadUrl()` でページを開きます。
2. Blink の `Document::ImplicitClose()` が `IsTceTvPage()` で対象を判定し、YouTube TV のメイン画面で JS を読み込みます。`GetVersion()` が `X.Y.Z-dev.N` の場合は、Pages への通信を始めずに同梱版だけを使います。安定版と通常の開発版は Pages を読み込みます。別に行う HEAD リクエストは接続確認用で、これだけが失敗しても同梱版には切り替わりません。
3. 取得に失敗した場合や8秒以内に開始できない場合は `window.TceScript.load()` が `CobaltActivity.BundledScript` を通して APK 同梱版を読み込みます。JS 側の `window.__tceStarted` が二重起動を防ぎます。再生にはインターネット接続が必要です。

配信先を変える場合は、取得と HEAD、上表の許可条件、JS 側の `mods/dev/cobalt.mjs` を一緒に確認します。許可する送信先は必要な範囲に絞ります。

## JavaScript と Android の連携

- **端末情報やピクチャーインピクチャー**　`window.h5vcc.tizentube` の `GetVersion()` や `EnterPIP()` は [IDL](../../third_party/blink/renderer/modules/cobalt/h5vcc_tizen_tube/h_5_vcc_tizen_tube.idl) → [Blink](../../third_party/blink/renderer/modules/cobalt/h5vcc_tizen_tube/h_5_vcc_tizen_tube.cc) → [Starboard](../../starboard/android/shared/base_starboard_bridge.cc) → [BaseStarboardBridge.java](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/BaseStarboardBridge.java) の順に追えます。
- **アプリ内更新**　JS の `mods/features/releases.js` が対象の APK を選び、`updater.js` が利用者の確認後に `window.TceUpdater.download()` を呼びます。Android 側では `TceUpdater` が重複する依頼を防ぎ、`TceApkDownloader` が保存済み APK の再利用か取得を行い、容量と SHA-256 を確認します。どちらの経路でも `TceApkVerifier` がアプリ ID、版、署名者、インストール済み APK と同じ CPU 向けかを検査します。旧 `InstallAppFromURL()` は独自版で無効です。
- **インストール確認**　取得中にホームへ戻った場合は、アプリが再び操作できる状態になってから `openInstaller()` が Android の確認画面を一度だけ開きます。キャンセル後や Android がアプリのプロセスを終了した後は、更新を再度選んでください。保存済みの APK が残っていれば再検証して使います。

## 独自機能の置き場所

既存の連携を拡張するときは対応する処理の近くに置きます。独自の Java クラスは `TceUpdater` のように `Tce` と役割を組み合わせ、Android リソースは `tce_` で始めます。Java のテストは `src/test/java` の同じパッケージに `クラス名Test.java` として置きます。追加したリソースや Java ファイルは対応する `BUILD.gn` に登録します。

PC 用の独自ツールと検査は [`tools/tce/`](../../tools/tce/) にまとめます。Python は `test_対象名.py`、Node.js は `対象名.test.mjs` で検査対象を示します。CI で新たに参照するソースは [取得対象の一覧](../../.github/workflows/tce-checks.yml)と[配布準備の一覧](../../.github/workflows/release.yml)の両方に加えます。

## 本家の更新を調べる

両リポジトリに `origin/dev` と `upstream/main` がある環境で [比較ツール](../../tools/tce/upstream.py) を使えます。JS 側の場所は既定で `../TizenTube` です。`--js <パス>` で変更できます。

```sh
python -B tools/tce/upstream.py --fetch
python -B tools/tce/upstream.py --check
```

最初の行は最新の参照を取得し、双方のコミット数、本家と変更箇所が重なるファイル、再ビルドに影響する変更を表示します。同じファイルを変更していても、必ず競合するとは限りません。引数なしでは取得済みの参照を使います。

次の行は比較に加えて、手元の両リポジトリをテストします。事前に JS 側の `mods/` で `npm ci --ignore-scripts` を実行してください。どちらも本家の変更を取り込まず、作業ブランチも切り替えません。取り込むときは同期用ブランチで変更を確認し、取り込み後に再検証します。
