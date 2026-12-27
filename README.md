# TizenTube Cobalt Enhanced

Android TV・Google TV 向けの [TizenTube Cobalt](https://github.com/reisxd/TizenTubeCobalt) の非公式フォークです。本家の操作感を保ちながら、不具合の修正とリモコン操作の改善を進めています。

**APK はまだ公開していません。** 公開後はこのリポジトリの [Releases](https://github.com/naoverse06/TizenTubeCobaltEnhanced/releases) からダウンロードできます。本家の配布ページや AFTVnews のコードで入手できるのは本家版です。

## テレビで使う

- 広告のフィルタリング、SponsorBlock、再生速度などの機能をテレビのリモコンで操作できます。
- アプリ ID は `app.tizentube.cobalt.enhanced` です。本家と併用でき、ログイン情報や設定は別々に保存されます。
- 開発版と配布版では署名鍵が異なります。開発版に配布版を上書きすることはできません。

## アプリの更新

「TizenTube Cobalt Enhanced の設定」→「TizenTube Cobalt Enhanced の更新」で受け取る版を選べます。

| 「先行版（dev）も受け取る」 | 更新の対象 |
| --- | --- |
| オフ（初期設定） | 正式版（`main`）のみ |
| オン | 正式版と先行版（`dev`）の両方 |

オフに戻すと、今の版より新しい正式版が出るまで待ちます。アプリを入れ直す必要はありません。

起動時の自動確認をオフにしても手動で確認できます。「後で確認する」は自動確認を24時間停止します。「更新をダウンロードする」を選ぶと、アプリが端末に合う APK を取得・検証します。最後に Android の確認画面でインストールを許可してください。

## 開発に参加する

| 目的 | 案内 |
| --- | --- |
| 不具合を報告する、修正を試す | [参加手順とテスト](CONTRIBUTING.md) |
| 起動、更新、アプリ名やアイコンの実装を探す | [Android 側の開発ガイド](docs/tce/development.md) |
| 広告、再生操作、設定画面を変更する | [TizenTube Enhanced（JavaScript）](https://github.com/naoverse06/TizenTubeEnhanced) |
| APK を作成する、配布の準備をする | [ビルド手順](docs/tce/build.md)・[配布手順](docs/tce/releases.md) |

## クレジットとライセンス

本プロジェクトは [TizenTube Cobalt](https://github.com/reisxd/TizenTubeCobalt)、[TizenTube](https://github.com/reisxd/TizenTube)、[Cobalt](https://github.com/youtube/cobalt) を基に、独立して運営しています。[ルートのライセンス](LICENSE)、[Starboard のライセンス](starboard/LICENSE)、各ソースと依存ライブラリの著作権・ライセンス表示をご確認ください。

<details>
<summary>English</summary>

TizenTube Cobalt Enhanced is an independent, unofficial fork of TizenTube Cobalt for Android TV and Google TV. **No APK has been released yet.** Future builds will appear in [Releases](https://github.com/naoverse06/TizenTubeCobaltEnhanced/releases). The app keeps its data separate from the original app. Development and release builds use different signing keys.

In **TizenTube Cobalt Enhanced Settings**, open **TizenTube Cobalt Enhanced updates**. Stable releases are the default. Enable **Include previews (dev)** to receive previews as well. Android asks you to confirm installation.

See the [contribution guide](CONTRIBUTING.md) for Android development and [TizenTube Enhanced](https://github.com/naoverse06/TizenTubeEnhanced) for playback controls, settings and update prompts.

</details>
