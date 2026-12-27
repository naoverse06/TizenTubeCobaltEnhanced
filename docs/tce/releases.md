# GitHub Releases で APK を配布する

[開発版 APK のビルド](build.md)と配布用の署名は別の作業です。以下のコマンドは APK リポジトリのルートで実行します。

| 目的 | 使用する処理 | 影響 |
| --- | --- | --- |
| 次の版を試算する | `plan_release.py` | PC 内で計算し、`--save` のときだけ候補を保存 |
| 公開前に動作を確認する | `prepare_release.py` の通常実行 | 両 CPU 向けにビルドし、一時的なテスト鍵で署名 |
| 配布用 APK を準備する | `--distribution` | GitHub の履歴を照合し、配布鍵で署名 |
| 下書きを送信する | `--distribution --create-draft` | GitHub に両 APK と `notes.md` の内容を送信 |
| 公開後の結果を記録する | `--record-published` | GitHub の公開情報を読み、PC に照合結果を保存 |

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
- [Android 側の更新処理](../../cobalt/android/apk/app/src/main/java/dev/cobalt/coat/TceUpdater.java)はダウンロードしたファイルの SHA-256、アプリ ID、インストール済みアプリとの署名者の一致、版、CPU 別のライブラリを確認します。配布前に両 CPU で旧版からの更新、設定保持、許可拒否とキャンセルを確認してください。

## ビルドせずに次の版と変更履歴を確認する

JS リポジトリを隣の `../TizenTube` に置きます。初回は JS 側の `.github/tce` で `npm ci --ignore-scripts` を実行します。[版の計算](../../tools/tce/plan_release.py)はローカルで完結します。GitHub への接続、タグ作成、ビルド、署名は行いません。

```powershell
python -B tools/tce/plan_release.py --demo
python -B tools/tce/plan_release.py --channel dev
python -B tools/tce/plan_release.py --channel main --save
```

- `--demo` は架空の変更で先行版から正式版までを試算します。保存はできません。
- `--channel` は両リポジトリの現在のコミットを使います。ブランチは切り替えません。未コミットの変更は含みません。署名が途中で止まった場合を除き、対象のコミットがなければ候補を作りません。
- 初回の仮値は `1.0.0` と `versionCode` の `1` です。初回だけ `--initial-version` と `--first-code` で変更できます。両 CPU で同じ番号を使います。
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
