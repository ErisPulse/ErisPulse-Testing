[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-Testing" />

# ErisPulse-Testing

**ErisPulse 公式テストツールキット — TestBot、イベントファクトリー、返信キャプチャとディスパッチチェーンアサーション**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/experimental.svg" alt="ErisPulse">
</p>

</div>

---

`TestBot` はすべての送信メッセージをキャプチャする Mock アダプターを登録し、実際のイベントディスパッチパイプラインを駆動し、各ディスパッチの**完全な決定チェーン**を返します：コマンドマッチ、スコープ、ACL、マスター、権限、クールダウン、引数解析、実行結果、ミドルウェア拒否。

## インストール

```bash
pip install ErisPulse-Testing
```

**バージョン要件**：コア機能（TestBot、sleep 不要の dispatch drain、送信アサーション、`wait_reply` シミュレーション、モジュールロード）は `ErisPulse>=2.8.5`（PyPI 最新安定版を含む）で動作し、そのまま CI/CD で使用できます。高度な機能（ディスパッチ決定チェーン、`patch_dependency`、ミドルウェア拒否の観測、コマンドの `cooldown=` / `args=` 引数）は `ErisPulse>=2.9.0-dev` が必要です。旧バージョンでは自動的に劣化し、明確なエラーを返します（`DispatchTrace.available` が False）。

## クイックスタート

```python
import pytest
from ErisPulse.Core.Event.command import command
from ErisPulse_Testing import TestBot, create_command_event

async def test_daily(make_testbot):
    async with make_testbot(prefix="/") as bot:
        @command("daily", cooldown="1d", cooldown_reply="今天已签到")
        async def daily(event):
            await event.reply("签到成功！")

        await bot.dispatch(create_command_event("daily", user_id="123"))
        assert bot.last_reply.text == "签到成功！"

        await bot.dispatch(create_command_event("daily", user_id="123"))
        bot.assert_reply_contains("今天已签到")   # 2回目はクールダウンに当たる
```

`async with TestBot()` に入ると MockAdapter を登録し、イベント重複排除を無効化し、設定オーバーライドを適用します。抜けるとフレームワークのグローバル状態を自動的にクリーンアップするため、テストケース間で汚染が起きません。

## イベントファクトリー

| 関数 | 説明 |
|------|------|
| `create_message_event(text, user_id=..., group_id=None, ...)` | メッセージイベント。`group_id` が空ならプライベートチャット |
| `create_command_event("roll 3", prefix="/")` | コマンドメッセージ（プレフィックスを自動付与。付与済みなら重複しない） |
| `create_notice_event(type, ...)` | 通知イベント（例 `friend_add`） |
| `create_request_event(type, ...)` | リクエストイベント（例：友達申請） |
| `create_meta_event("connect", ...)` | meta イベント（connect で Bot をオンラインにできる） |

すべてのイベントは uuid 一意の `id` を使用し、フレームワークのイベント重複排除を自然に回避します。

注意：合成イベントには**プラットフォームの生ペイロードが含まれません**——`event.get_raw()` は空の dict を返します。グループチャット / プライベートチャットなどの判定には `event.is_group_message()` / `event.get_detail_type()` / `event.get_group_id()` などのアクセサーを使い、raw を読まないでください。

## ディスパッチとインタラクション

```python
trace = await bot.dispatch(event)        # ディスパッチ + ハンドラー完了待ち + 決定チェーンを返す
await bot.dispatch(event, drain=False)   # インタラクションの初回メッセージ：待たない（wait_reply ハンドラーは常駐）
await bot.send_message("你好")           # メッセージディスパッチのショートカット
await bot.reply_as("18", user_id="u1")   # wait_reply のユーザー返信をシミュレート（waiter の準備完了を自動で待つ）
```

`dispatch()` は emit 後に進行中のすべてのハンドラー Task を gather します。戻った時点で処理完了です。

## 送信アサーション

```python
bot.replies                # すべての送信（SentMessage のリスト）
bot.last_reply.text        # 直近の返信のテキスト
bot.replies_to("123")      # 送信先でフィルタ
bot.clear_replies()        # フェーズ間でアサーションを分離
bot.assert_replied()                       # 送信が存在
bot.assert_replied(contains="签到", to="123")
bot.assert_not_replied()                   # 送信が一切ない
bot.assert_reply_contains("签到成功")       # 指定テキストを含む送信が存在
await bot.wait_for_reply(timeout=2)        # 非同期返信の出現を待つ
```

`SentMessage` のフィールド：`text`（最初の text セグメント）、`segments`（完全なメッセージセグメント）、`target_type` / `target_id` / `bot_id`（送信コンテキスト）、`has_modifier("at")` など。

## モジュールロード

```python
await bot.load_module("MyModule")   # 登録済みモジュール名（フレームワーク sdk.init() の entry-point 発見が必要）
await bot.load_module(MyModule)     # または BaseModule サブクラス（自動 register + load、推奨）
await bot.unload_module("MyModule")
```

`on_load` 内で登録されたコマンド / イベントハンドラーはモジュールに帰属し、アンロード時に自動クリーンアップされるため、「アンロード後にコマンドが無効になる」ことを直接アサートできます。
注意：文字列形式は **entry-point スキャンを行いません**（TestBot はフレームワークの発見フローを初期化しない）。モジュールが登録済みの場合にのみ使えます。ソフト依存モジュールをテストする場合はクラスオブジェクトを直接渡す（または自分で `module.register` してから名前を渡す）してください。

## 依存関係の差し替え

```python
with bot.patch_dependency(get_session, fake_session) as mock:
    await bot.dispatch(create_command_event("query"))
    assert mock.called
```

差し替えるのはコマンドレジストリ内の `Depends(get_session)` 宣言が参照する関数です。with を抜けると自動的に復元されます。

## 設定オーバーライド

```python
bot = TestBot(prefix="//", config={
    "ErisPulse.event.command.case_sensitive": False,
    "MyModule.api_key": "test-key",     # モジュール設定（self.cfg で読める）
})
```

設定のメモリ層経由で注入され、コマンドプレフィックスなどはホットリロードで即座に反映されます。2点注意：

1. **永続化**：オーバーライドはフレームワークの遅延書き込みポリシー（デフォルト約5秒）に従い cwd の `config/config.toml` に書き込まれます——被テストプロジェクトのリポジトリでは `config/` を `.gitignore` に追加してください。
2. **モジュールの実行時書き戻しとの競合（既知の制限）**：被テストモジュールが設定をセクション全体で書き戻す（`self.cfg = ...`、例：購読リスト）場合と、このドット区切りオーバーライドが併存すると、SDK ConfigManager の読み書き一貫性の問題があります——モジュールのセクション全体読み取りはオーバーライド値を見られない可能性があり、オーバーライドも書き込み時にセクション全体の書き戻しで上書きされる可能性があります（SDK は ErisPulse 2.9.0-dev.1 で修正済み、2.8.x は依然影響を受けます）。「実行時に設定を書き戻す」ケースでは、2.8.x 上で fixture 内でセクション全体の書き戻しにより関連設定セクションをリセットすることを推奨します。

## ディスパッチ決定チェーン（「コマンドがなぜ発火しないか」の調査。EP >= 2.9.0-dev が必要）

```python
trace = await bot.dispatch(create_command_event("dailyx", user_id="123"))

trace.verdict        # executed / rejected / dropped / failed / no_match / passed
trace.explain()      # 行ごとの因果説明（現在の言語）
trace.command        # マッチしたコマンド名（未マッチは None）
trace.steps("cooldown")              # ステージで判定記録をフィルタ

trace.assert_executed("daily")  # 実行をアサート（失敗時は完全な因果チェーンを添付）
trace.assert_rejected()         # 権限系の判定による拒否をアサート
trace.assert_dropped()          # サイレントドロップをアサート（クールダウンなど）
trace.assert_no_match()         # コマンド未マッチをアサート
```

判定のカバー範囲：コマンドテキスト判定、コマンドマッチ（未マッチ時はスペル提案を添付）、スコープ、ユーザー ACL、マスターチェック、権限関数、クールダウンのサイレントドロップ、引数解析、実行結果、ミドルウェア拒否。
判定ポイントはフレームワークに内蔵（`ErisPulse.Core.Event.trace`）。本番環境でも `start_dispatch_trace()` で同じデータを収集できます。

## pytest fixtures

- `testbot`：function スコープの標準 TestBot
- `make_testbot(**kwargs)`：カスタム引数ファクトリー（`prefix` / `config` / `platform` / `bot_id` ...）

インストール後自動的に利用可能（pytest11 entry point）。`asyncio_mode = "auto"` の設定を推奨します。

## `tests/devs/test_adapter.py` との分担

本パッケージは**オフラインのユニット / 統合テスト**向け（ネットワークに接続せず、MockAdapter が送信をキャプチャ）。実際のアダプタープラットフォームに対するスモークテストは、フレームワークリポジトリの `tests/devs/test_adapter.py` 総合テストフレームワークを使用してください。

## 詳細ドキュメント

- [docs/en/api.md](docs/en/api.md)：TestBot 全量 API リファレンス
- [docs/en/compatibility.md](docs/en/compatibility.md)：バージョン互換マトリクス、劣化動作と既知の制限
- [docs/zh-CN](docs/zh-CN/README.md)：簡体字中国語ドキュメント

## License

MIT