[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-Testing" />

# ErisPulse-Testing

**Official ErisPulse testing toolkit — TestBot, event factories, reply capture and dispatch-chain assertions**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/experimental.svg" alt="ErisPulse">
</p>

</div>

---

`TestBot` registers a mock adapter that captures every outbound message, drives the real event dispatch pipeline, and returns the **full decision chain** of each dispatch: command match, scope, ACL, master, permission, cooldown, argument parsing, execution result, middleware veto.

## Install

```bash
pip install ErisPulse-Testing
```

**Version requirements**: core features (TestBot, sleep-free dispatch drain, outbound assertions, `wait_reply` simulation, module loading) work with `ErisPulse>=2.8.5`, including the latest stable release on PyPI, and are ready for CI/CD. Advanced features (dispatch trace, `patch_dependency`, middleware-veto observation, `cooldown=` / `args=` command kwargs) require `ErisPulse>=2.9.0-dev`; on older versions they degrade automatically with a clear error (`DispatchTrace.available` is False).

## Quick start

```python
import pytest
from ErisPulse.Core.Event.command import command
from ErisPulse_Testing import TestBot, create_command_event

async def test_daily(make_testbot):
    async with make_testbot(prefix="/") as bot:
        @command("daily", cooldown="1d", cooldown_reply="Already claimed today")
        async def daily(event):
            await event.reply("Checked in!")

        await bot.dispatch(create_command_event("daily", user_id="123"))
        assert bot.last_reply.text == "Checked in!"

        await bot.dispatch(create_command_event("daily", user_id="123"))
        bot.assert_reply_contains("Already claimed today")   # cooldown hit
```

Entering `async with TestBot()` registers the MockAdapter, disables event deduplication and applies config overrides; exiting automatically cleans up the framework's global state, so test cases never pollute each other.

## Event factories

| Function | Description |
|------|------|
| `create_message_event(text, user_id=..., group_id=None, ...)` | Message event; empty `group_id` means a private chat |
| `create_command_event("roll 3", prefix="/")` | Command message (prefix added automatically, never doubled) |
| `create_notice_event(type, ...)` | Notice event (e.g. `friend_add`) |
| `create_request_event(type, ...)` | Request event (e.g. friend request) |
| `create_meta_event("connect", ...)` | Meta event (connect brings the bot online) |

Every event carries a uuid-unique `id`, naturally bypassing the framework's event deduplication.

Note: synthetic events **contain no raw platform payload** — `event.get_raw()` returns an empty dict. To distinguish group / private chats, use accessors such as `event.is_group_message()` / `event.get_detail_type()` / `event.get_group_id()`; do not read raw.

## Dispatch and interaction

```python
trace = await bot.dispatch(event)        # dispatch + wait for handlers + return the decision chain
await bot.dispatch(event, drain=False)   # first interaction message: don't wait (wait_reply handlers stay alive)
await bot.send_message("hello")          # shortcut for message dispatch
await bot.reply_as("18", user_id="u1")   # simulate a wait_reply user reply (waits for the waiter automatically)
```

After emit, `dispatch()` gathers all in-flight handler tasks; when it returns, processing is complete.

## Outbound assertions

```python
bot.replies                # all outbound messages (list of SentMessage)
bot.last_reply.text        # text of the most recent reply
bot.replies_to("123")      # filter by target
bot.clear_replies()        # isolate assertions between phases
bot.assert_replied()                       # at least one outbound message
bot.assert_replied(contains="Checked", to="123")
bot.assert_not_replied()                   # no outbound message at all
bot.assert_reply_contains("Checked in")    # an outbound message contains the given text
await bot.wait_for_reply(timeout=2)        # wait for an async reply to appear
```

`SentMessage` fields: `text` (first text segment), `segments` (full message segments), `target_type` / `target_id` / `bot_id` (send context), `has_modifier("at")`, etc.

## Module loading

```python
await bot.load_module("MyModule")   # a registered module name (requires framework sdk.init() entry-point discovery)
await bot.load_module(MyModule)     # or a BaseModule subclass (auto register + load, recommended)
await bot.unload_module("MyModule")
```

Commands / event handlers registered inside `on_load` belong to the module and are cleaned up on unload, so you can directly assert "the command no longer fires after unload".
Note: the string form **does not scan entry points** (TestBot does not initialize the framework discovery flow); it only works when the module is already registered. To test a soft-dependency module, pass the class object directly (or `module.register` it yourself and then pass the name).

## Dependency patching

```python
with bot.patch_dependency(get_session, fake_session) as mock:
    await bot.dispatch(create_command_event("query"))
    assert mock.called
```

This replaces the function referenced by `Depends(get_session)` declarations in the command registry; the original is restored automatically when the with block exits.

## Config overrides

```python
bot = TestBot(prefix="//", config={
    "ErisPulse.event.command.case_sensitive": False,
    "MyModule.api_key": "test-key",     # module config (readable via self.cfg)
})
```

Overrides are injected through the config memory layer; command prefixes and the like take effect immediately via hot reload. Two caveats:

1. **Persistence**: overrides follow the framework's delayed-write policy (about 5 seconds by default) and land in `config/config.toml` under the cwd — add `config/` to `.gitignore` in the project under test.
2. **Conflict with module runtime write-back (known limitation)**: when the module under test writes back whole config sections (`self.cfg = ...`, e.g. subscription lists) alongside these dotted overrides, there is a read/write consistency issue in the SDK ConfigManager — a whole-section read by the module may miss the override, and the override may be overwritten by a whole-section write-back on flush (fixed in the SDK as of ErisPulse 2.9.0-dev.1; 2.8.x is still affected). For cases involving "runtime config write-back" on 2.8.x, reset the relevant config sections in a fixture using whole-section write-back.

## Dispatch trace (debugging "why didn't my command fire"; requires EP >= 2.9.0-dev)

```python
trace = await bot.dispatch(create_command_event("dailyx", user_id="123"))

trace.verdict        # executed / rejected / dropped / failed / no_match / passed
trace.explain()      # line-by-line causal explanation (current language)
trace.command        # matched command name (None when unmatched)
trace.steps("cooldown")              # filter decision records by stage

trace.assert_executed("daily")  # assert execution (full causal chain attached on failure)
trace.assert_rejected()         # assert rejection by a permission-class decision
trace.assert_dropped()          # assert silent drop (cooldown, etc.)
trace.assert_no_match()         # assert no command matched
```

Decisions covered: command-text check, command match (with spelling suggestions on miss), scope, user ACL, master check, permission functions, cooldown silent drop, argument parsing, execution result, middleware veto.
Decision points are built into the framework (`ErisPulse.Core.Event.trace`); in production the same data can be collected via `start_dispatch_trace()`.

## pytest fixtures

- `testbot`: function-scoped standard TestBot
- `make_testbot(**kwargs)`: factory with custom arguments (`prefix` / `config` / `platform` / `bot_id` ...)

Available automatically after installation (pytest11 entry point). Configuring `asyncio_mode = "auto"` is recommended.

## Division of labor with `tests/devs/test_adapter.py`

This package targets **offline unit / integration tests** (no network, MockAdapter captures outbound); for smoke tests against real adapter platforms, use the `tests/devs/test_adapter.py` comprehensive test framework in the main framework repo.

## Detailed documentation

- [docs/en/api.md](docs/en/api.md): full TestBot API reference
- [docs/en/compatibility.md](docs/en/compatibility.md): version compatibility matrix, degradation behavior and known limitations
- [docs/zh-CN](docs/zh-CN/README.md): Simplified Chinese documentation

## License

MIT