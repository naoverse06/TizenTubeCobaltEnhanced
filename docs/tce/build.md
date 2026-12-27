# Android TV 用の開発版 APK を作る

画面や再生操作の変更は、既存の Android 連携で対応できれば [開発版でローカルの JS を試す](https://github.com/naoverse06/TizenTubeEnhanced/blob/dev/docs/development.md#apk-を作り直さずにテレビで試す)だけで確認できます。Android 側を変更したときは、先に [PC での検査](../../CONTRIBUTING.md#apk-を作り直す前の確認)を行います。

## ビルド環境

この手順は、専用 WSL 環境 `CobaltBuild` と Windows の起動ファイルを用意済みの環境向けです。起動ファイルと SDK はこのリポジトリには含まれません。Android Studio で Windows 側のソースを編集し、WSL では同期されたソースを GN と Ninja でビルドします。開発用のターゲットは [`//cobalt/android:cobalt_apk`](../../cobalt/android/BUILD.gn) です。

- 同期元は固定です。別の作業コピーを開いた場合はビルド対象を確認します。WSL 側で直接編集すると次の同期で変更が失われることがあります。
- この環境では APK リポジトリの隣に JS リポジトリを `../TizenTube` の名前で置きます。初回と依存関係の変更時は JS 側の `mods/` で `npm ci --ignore-scripts` を実行します。
- 2種類の CPU でソースを共有します。必要な CPU だけを選び、同時にはビルドしません。端末が対応する CPU は `adb -s <端末名> shell getprop ro.product.cpu.abilist` で確認できます。

## 開発版を差分ビルドする

PowerShell で `$build = "$HOME\AppData\Local\TizenTubeCobalt"` を設定し、次のうち必要なコマンドを実行します。

| 対象 | コマンド | Windows 側の出力 |
| --- | --- | --- |
| ARM 32 ビット（`armeabi-v7a`） | `& "$build\Build-Cobalt-32.cmd" --no-pause` | `out/android-arm_devel/apks/Cobalt.apk` |
| ARM 64 ビット（`arm64-v8a`） | `& "$build\Build-Cobalt.cmd" --no-pause` | `out/android-arm64_devel/apks/Cobalt.apk` |

両方が必要な場合は `& "$build\Build-Cobalt-Both.cmd" --no-pause` を使います。[一括処理](../../tools/tce/build_both.py)は32ビット版、64ビット版の順に実行し、失敗または自動停止で終了します。途中でソースを変更しないでください。

### 大規模な再コンパイルを避ける

この環境の起動ファイルは、コンパイルが200件以上、または全工程が1,000件以上と予測された時点で停止します。履歴の欠落や依存関係の再同期が必要な場合にも停止します。終了コード `78` が返ったら、ログの停止理由と予定件数、対象 CPU、同期元、GN の設定を確認します。`--no-pause` を付けても保護は有効です。

失敗や停止の後には前回の APK が残ることがあります。終了コードと生成物を照合し、WSL の `out/android-arm_devel/` と `out/android-arm64_devel/` は中間ファイルやビルド履歴ごと保持してください。

## APK に同梱する JavaScript

専用の起動ファイルは JS の生成と WSL への配置も行います。別のビルド環境で同じ内容を用意する場合は、以下の手順を使います。

GN で APK を作る前に、[TizenTube Enhanced](https://github.com/naoverse06/TizenTubeEnhanced) の同梱対象の版を選び、`mods/` で `npm ci --ignore-scripts` と `node delivery/build.mjs` を実行します。次の3ファイルを、ビルドする Cobalt のソースツリーの `cobalt/android/tce-assets/` にファイル名を変えずに置きます。このフォルダは Git 管理外です。

- `mods/dist/tce-pages/v1/userScript.js`
- `mods/dist/tce-pages/v1/manifest.json`
- `mods/dist/tce-pages/LICENSE.txt`

[ビルド定義](../../cobalt/android/BUILD.gn)で APK 内の `assets/tce/` に収録します。配信版と同梱版の切り替えは[開発ガイド](development.md)を参照してください。

## 生成物を確認する

両 CPU の既存の開発版を照合するには、APK リポジトリのルートで `python -B tools/tce/build_both.py --verify-only` を使います。Python 3.11 以上、Java、Android SDK Build Tools 36.0.0 を使用し、WSL を起動せずに署名、CPU、版、同梱 JS などを検査します。既存の APK の検査だけでは、最新の変更が入ったかどうかは判断できません。

端末で起動と変更箇所を確認します。配布候補の生成と署名は[配布手順](releases.md)に分けています。
