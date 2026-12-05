# MIDI to MP4 Studio

GitHub Pagesで動作する、ブラウザー内完結型のMIDI動画変換アプリです。MIDIの音声合成とMP4生成は利用者の端末上で行われ、MIDIやSoundFontはサーバーへアップロードされません。

## GitHub Pagesへデプロイ

1. `midi2mp4_app` の中身をGitHubリポジトリのルートへ登録します。リポジトリの直下に `.github/` と `web/` がある構成にしてください。
2. GitHubリポジトリの **Settings → Pages** を開き、Sourceを **GitHub Actions** にします。
3. `main` ブランチへpushするか、Actionsタブから **Deploy MIDI to MP4 Studio** を手動実行します。
4. デプロイ完了後、Settings → Pagesに表示されるURLを開きます。

ワークフローは`web/`をビルドしてPagesへ公開し、リポジトリ名に合わせたベースパスを自動設定します。

## ローカルで実行

Node.js 22以降を使用します。

```powershell
cd "$HOME\midi2mp4_app\web"
npm ci
npm run dev


```

開発サーバーは表示されたlocalhostのURLで確認できます。本番ビルドは `npm run build` で実行し、`web/dist/` に生成されます。

## 動作条件と制約

- WebCodecs、AudioWorklet、OfflineAudioContextに対応した最新のChromeまたはEdgeを推奨します。GitHub Pagesまたはlocalhostなどのセキュアコンテキストが必要です。
- MIDIは一度に最大5曲まで追加できます。曲の長さに固定の上限はありません。
- SoundFont（SF2 / SF3）の選択が必要です。利用するSoundFontのライセンス条件を確認してください。
- 長い曲、高い解像度、60 FPSは、変換時間とメモリ使用量が増えます。実際に処理できる長さは端末の性能やブラウザーのリソース上限に依存します。