# autona-webhook（Webhook 送信）

Autona の公式プラグイン `taguyan.webhook`。リザルト画像と試合の結果を Discord / Slack の Webhook に送ります。

Autona's official plugin `taguyan.webhook`: posts result images and match results to a Discord or Slack webhook. Discord gets the image and the text; Slack gets the text only.

## 入れ方

Autona のプラグインのページの「探す」で「Webhook 送信」の「入れる」を押し、同意の画面を確かめて導入します。新しい版が出ると、プラグインのページに「更新あり」が出ます（自動では入れません）。

## 何ができるか

| ジョブ | 起動のしかた | 送る物 |
|-------|------------|-------|
| `post_image`（リザルト画像を送る） | リザルトのページの「プラグイン ▾ → Webhook に送る」／フック「保存したら自動で送る」 | Discord: 画像＋本文。Slack: 本文だけ |
| `post_match`（試合の結果を送る） | フック「試合が決まったら結果を送る」だけ（手動では起動しない） | `Winners Semi-Final PlayerA 3-1 PlayerB` の 1 行。書き方「各ゲームも」なら各ゲームのキャラクターも |

フックは Autona 側で既定は無効です。プラグインのページでフックごとに有効にしてください。

## 設定

| 設定 | 内容 |
|------|------|
| Webhook の URL（`webhook_url`・秘密） | Discord か Slack の Incoming Webhook の URL。Autona が暗号化して保存し、環境変数でだけプラグインに渡します（`request.json`・ログには出ません） |
| メンション（`mention`） | `しない`（既定）か `@here` |

受ける URL は次の形だけです。それ以外は `unsupported_host` で止まり、何も送りません。

- Discord: `https://discord.com/api/webhooks/<id>/<token>`（`discordapp.com`・`/api/v10/…`・`?thread_id=<数字>` も可）
- Slack: `https://hooks.slack.com/services/<…>/<…>/<…>`

## Discord と Slack の違い

- **Discord** は multipart で画像ファイル（`files[0]`）と本文（`payload_json`）を送ります。画像は 1 枚 10 MB まで
- **Slack** の Incoming Webhook はファイルを受けないので、**本文だけ**を送ります。`post_image` で本文が空なら送る物が無いので `nothing_to_send` で止まります

## メンションと入力の扱い

選手名などの試合の記録は、スコアボードに書ける相手が決められる値なので信用しません。

- 本文中の `@everyone` / `@here` は鳴らないように崩して送ります。Discord には `allowed_mentions: {"parse": []}` を付けます
- 鳴らすのは設定「メンション」が `@here` の時に先頭へ付ける `@here`（Slack は `<!here>`）だけです
- Discord では試合の記録の文字を Markdown として解釈させません（`\_` などで逃がす）。Slack では `& < >` を逃がします

## エラー

| code | 意味 |
|------|------|
| `missing_url` | URL が未設定 |
| `unsupported_host` | Discord / Slack の Webhook の URL ではない |
| `nothing_to_send` | Slack で本文が空 |
| `invalid_input` | 入力のファイル（画像・試合の記録）を読めない |
| `too_large` | 画像が大きすぎる（10 MB 超・HTTP 413） |
| `webhook_not_found` | Webhook が無い・無効（HTTP 401 / 403 / 404 / 410） |
| `rejected` | 送信を受け付けなかった（HTTP 400） |
| `rate_limited` | 送りすぎ（HTTP 429。待ち時間が 5 秒以内なら 1 回だけ送り直す） |
| `server_error` | 相手のサーバーの失敗（HTTP 5xx） |
| `timeout` | 8 秒以内に応答が無い（届いていることもある） |
| `network_error` | 接続できない |
| `unexpected_response` | 想定外の応答（転送 3xx など。転送には従いません） |

中止は送信の前なら止まります（`cancelled`）。送信が始まった後は送り終えてから `done` で終わります。

## 開発

```
autona-webhook/
  plugin.json        マニフェスト（entry: bin/webhook.exe）
  worker.py          ワーカー（標準ライブラリだけ）
  autona_plugin.py   公式 SDK の写し（Autona の sdk/autona_plugin.py。更新は上書きコピー）
  icon.png  LICENSE
  build.py           exe のビルド
  tests/             pytest（ローカルのサーバーに向けて送る。実際の Discord / Slack には送らない）
```

```bash
python -m pytest tests                                   # テスト（ビルド後は exe のテストも走る）
python build.py --check                                  # exe をビルドし、偽ホストで dev / 導入済みの両方を検査
python autona_plugin.py check --dev .                    # 開発中のフォルダとして検査（要ビルド: entry が exe のため）
python autona_plugin.py check dist/taguyan.webhook       # 導入済みのフォルダとして検査
python autona_plugin.py run dist/taguyan.webhook post_match --trigger hook:match_decided \
  --input match=tests/fixtures/match_record.json --secret webhook_url=<テスト用の URL>
```

`run --secret` の値はシェルの履歴に残ります。本物の URL を入れないでください。

Autona で試すには、`python build.py` の後、プラグインのページの「開発者向け」→「開発中のフォルダを追加」でこのフォルダを選びます（`taguyan.` の id は開発中のフォルダなら通ります）。URL は画面から入れます。

### ビルド

必要な物: Python 3.8 以上・PyInstaller（ビルドの時だけ）・pytest（テストの時だけ）。

`python build.py` は `pyinstaller --onedir --name webhook worker.py` を `build/` で走らせ、出来た物を `bin/`（`bin/webhook.exe` と `bin/_internal/`）に入れ、配布の zip の中身になる `dist/taguyan.webhook/`（`plugin.json`・`LICENSE`・`icon.png`・`bin/`）を作ります。`--noconsole` は付けません（stdout にイベントを書くため。Autona は窓なしで起動します）。`bin/`・`build/`・`dist/` はコミットしません。

### リリースの前に

- `plugin.json` の `min_autona` は、開発中の Autona で動かすため今の本体の版（`2.4.0`）にしてあります。リリースの時に、アクションと `secret` が入った Autona の版（ADR-009 の P3 を含む版）に上げてください
- `version` を上げるときは `worker.py` の `VERSION` も揃えます（テストが突き合わせます）

## 変更履歴

- 1.0.1: README に入れ方を追記（動作の変更なし）
- 1.0.0: 初版

## License

MIT（`LICENSE`）。`autona_plugin.py` も MIT（著作者の表示はファイルの先頭）。
