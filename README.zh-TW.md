[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-Testing" />

# ErisPulse-Testing

**ErisPulse 官方測試工具包 — TestBot、事件工廠、回覆記錄與調度鏈斷言**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/experimental.svg" alt="ErisPulse">
</p>

</div>

---

`TestBot` 註冊一個捕獲全部出站訊息的 Mock 適配器，驅動真實的事件分發管線，並返回每次分發的**完整決策鏈**：命令命中、作用域、ACL、主人、權限、冷卻、參數解析、執行結果、中間件否決。

## 安裝

```bash
pip install ErisPulse-Testing
```

**版本要求**：核心功能（TestBot、dispatch 免 sleep drain、出站斷言、`wait_reply` 模擬、模組加載）兼容 `ErisPulse>=2.8.5`（含 PyPI 最新穩定版），可直接用於 CI/CD；高級功能（分發決策鏈、`patch_dependency`、中間件否決觀測、命令 `cooldown=` / `args=` 參數）需 `ErisPulse>=2.9.0-dev`，舊版本上自動降級並給出明確報錯（`DispatchTrace.available` 為 False）。

## 快速開始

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
        bot.assert_reply_contains("今天已签到")   # 第二次命中冷却
```

`async with TestBot()` 啟動時註冊 MockAdapter、關閉事件去重、應用配置覆寫；
退出時自動清理框架全局狀態，用例之間互不污染。

## 事件工廠

| 函數 | 說明 |
|------|------|
| `create_message_event(text, user_id=..., group_id=None, ...)` | 訊息事件；`group_id` 為空即私聊 |
| `create_command_event("roll 3", prefix="/")` | 命令訊息（自動加前綴，已帶前綴不重複） |
| `create_notice_event(type, ...)` | 通知事件（如 `friend_add`） |
| `create_request_event(type, ...)` | 請求事件（如好友申請） |
| `create_meta_event("connect", ...)` | meta 事件（connect 可讓 Bot 上線） |

所有事件使用 uuid 唯一 `id`，天然避開框架的事件去重。

注意：合成事件**不含平台原始報文**——`event.get_raw()` 返回空 dict。判斷
群聊 / 私聊等場景請用 `event.is_group_message()` / `event.get_detail_type()` /
`event.get_group_id()` 等訪問器，不要讀 raw。

## 分發與交互

```python
trace = await bot.dispatch(event)        # 分发 + 等待处理器落地 + 返回决策链
await bot.dispatch(event, drain=False)   # 交互首消息：不等待（wait_reply 处理器长驻）
await bot.send_message("你好")           # 消息分发快捷方式
await bot.reply_as("18", user_id="u1")   # 模拟 wait_reply 用户回复（自动等 waiter 就绪）
```

`dispatch()` 在 emit 後 gather 全部在途處理器 Task，返回即處理完成。

## 出站斷言

```python
bot.replies                # 全部出站（SentMessage 列表）
bot.last_reply.text        # 最近一条回复的文本
bot.replies_to("123")      # 按目标过滤
bot.clear_replies()        # 阶段间隔离断言
bot.assert_replied()                       # 存在出站
bot.assert_replied(contains="签到", to="123")
bot.assert_not_replied()                   # 无任何出站
bot.assert_reply_contains("签到成功")       # 存在包含指定文本的出站
await bot.wait_for_reply(timeout=2)        # 等待异步回复出现
```

`SentMessage` 字段：`text`（首個 text 段）、`segments`（完整訊息段）、
`target_type` / `target_id` / `bot_id`（發送上下文）、`has_modifier("at")` 等。

## 模組加載

```python
await bot.load_module("MyModule")   # 已注册的模块名（需框架 sdk.init() 完成 entry-point 发现）
await bot.load_module(MyModule)     # 或 BaseModule 子类（自动 register + load，推荐）
await bot.unload_module("MyModule")
```

`on_load` 內註冊的命令 / 事件處理器隨模組歸屬，卸載時自動清理，可直接斷言"卸載後命令失效"。
注意：字串形式**不做 entry-point 掃描**（TestBot 不初始化框架發現流程），僅適用於
模組已註冊的場景；測試軟依賴模組請直接傳類對象（或自行 `module.register` 後傳名字）。

## 依賴替換

```python
with bot.patch_dependency(get_session, fake_session) as mock:
    await bot.dispatch(create_command_event("query"))
    assert mock.called
```

替換的是命令註冊表中 `Depends(get_session)` 聲明引用的函數，with 退出自動還原。

## 配置覆寫

```python
bot = TestBot(prefix="//", config={
    "ErisPulse.event.command.case_sensitive": False,
    "MyModule.api_key": "test-key",     # 模块配置（self.cfg 可读）
})
```

經配置記憶體層注入，命令前綴等隨熱更新立即生效。兩點注意：

1. **落盤**：覆寫會隨框架的延遲寫盤策略（預設約 5 秒）落到 cwd 的
   `config/config.toml`——被測項目倉庫請把 `config/` 加入 `.gitignore`；
2. **與模組運行時寫回的衝突（已知限制）**：被測模組以整節寫回配置
   （`self.cfg = ...`，如訂閱列表）與這裡的點分覆寫並存時，存在 SDK
   ConfigManager 的讀寫一致性問題——模組整節讀取可能看不到覆寫值，
   覆寫也可能在落盤時被整節寫回覆蓋（SDK 已在 ErisPulse 2.9.0-dev.1
   修復，2.8.x 仍受影響）。涉及"運行時寫回配置"的用例，在 2.8.x 上
   建議在 fixture 裡以整節寫回方式重置相關配置節。

## 分發決策鏈（排查"命令為什麼沒觸發"；需 EP>=2.9.0-dev）

```python
trace = await bot.dispatch(create_command_event("dailyx", user_id="123"))

trace.verdict        # executed / rejected / dropped / failed / no_match / passed
trace.explain()      # 逐行因果说明（当前语言）
trace.command        # 命中的命令名（未命中为 None）
trace.steps("cooldown")              # 按阶段过滤判定记录

trace.assert_executed("daily")  # 断言执行（失败时附完整因果链）
trace.assert_rejected()         # 断言被权限类判定拒绝
trace.assert_dropped()          # 断言被静默丢弃（冷却等）
trace.assert_no_match()         # 断言未命中命令
```

判定覆蓋：命令文本判定、命令命中（未命中附拼寫建議）、作用域、用戶 ACL、
主人檢查、權限函數、冷卻靜默丟棄、參數解析、執行結果、中間件否決。
判定點由框架內置（`ErisPulse.Core.Event.trace`），生產環境同樣可用
`start_dispatch_trace()` 採集。

## pytest fixtures

- `testbot`：function 級標準 TestBot
- `make_testbot(**kwargs)`：自定義參數工廠（`prefix` / `config` / `platform` / `bot_id` ...）

安裝後自動可用（pytest11 entry point）。建議配置 `asyncio_mode = "auto"`。

## 與 `tests/devs/test_adapter.py` 的分工

本包面向**離線單元 / 集成測試**（不觸網、MockAdapter 捕獲出站）；
真連適配器平台的冒煙測試請使用框架倉庫的 `tests/devs/test_adapter.py` 綜合測試框架。

## 詳細文檔

- [docs/zh-CN/api.md](docs/zh-CN/api.md)：TestBot 全量 API 參考
- [docs/zh-CN/compatibility.md](docs/zh-CN/compatibility.md)：版本兼容矩陣、降級行為與已知限制
- [docs/en](docs/en/README.md)：English documentation

## License

MIT