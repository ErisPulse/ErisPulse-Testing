[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-Testing" />

# ErisPulse-Testing

**Официальный набор инструментов тестирования ErisPulse — TestBot, фабрики событий, перехват ответов и ассерты цепочки диспетчеризации**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/experimental.svg" alt="ErisPulse">
</p>

</div>

---

`TestBot` регистрирует mock-адаптер, перехватывающий все исходящие сообщения, запускает реальный конвейер диспетчеризации событий и возвращает **полную цепочку решений** каждой диспетчеризации: совпадение команды, область действия, ACL, мастер, права, кулдаун, разбор аргументов, результат выполнения, вето middleware.

## Установка

```bash
pip install ErisPulse-Testing
```

**Требования к версиям**: базовые возможности (TestBot, drain диспетчеризации без sleep, ассерты исходящих, симуляция `wait_reply`, загрузка модулей) работают с `ErisPulse>=2.8.5`, включая последний стабильный релиз на PyPI, и готовы к CI/CD. Расширенные возможности (цепочка решений диспетчеризации, `patch_dependency`, наблюдение вето middleware, kwargs команд `cooldown=` / `args=`) требуют `ErisPulse>=2.9.0-dev`; на старых версиях они автоматически деградируют с понятной ошибкой (`DispatchTrace.available` равно False).

## Быстрый старт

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
        bot.assert_reply_contains("今天已签到")   # второй вызов попадает в кулдаун
```

При входе в `async with TestBot()` регистрируется MockAdapter, отключается дедупликация событий и применяются переопределения конфигурации; при выходе глобальное состояние фреймворка автоматически очищается, поэтому тест-кейсы не загрязняют друг друга.

## Фабрики событий

| Функция | Описание |
|------|------|
| `create_message_event(text, user_id=..., group_id=None, ...)` | Событие сообщения; пустой `group_id` означает приватный чат |
| `create_command_event("roll 3", prefix="/")` | Командное сообщение (префикс добавляется автоматически, без дублирования) |
| `create_notice_event(type, ...)` | Событие уведомления (например `friend_add`) |
| `create_request_event(type, ...)` | Событие запроса (например заявка в друзья) |
| `create_meta_event("connect", ...)` | meta-событие (connect выводит бота в онлайн) |

Каждое событие несёт уникальный uuid `id`, естественно обходя дедупликацию событий фреймворка.

Внимание: синтетические события **не содержат сырой платформенный payload** — `event.get_raw()` возвращает пустой dict. Для различения групповых / приватных чатов используйте аксессоры `event.is_group_message()` / `event.get_detail_type()` / `event.get_group_id()`; не читайте raw.

## Диспетчеризация и взаимодействие

```python
trace = await bot.dispatch(event)        # диспетчеризация + ожидание обработчиков + возврат цепочки решений
await bot.dispatch(event, drain=False)   # первое сообщение взаимодействия: не ждать (обработчики wait_reply живут долго)
await bot.send_message("你好")           # ярлык диспетчеризации сообщения
await bot.reply_as("18", user_id="u1")   # симуляция ответа пользователя wait_reply (автоожидание готовности waiter)
```

После emit `dispatch()` собирает (gather) все выполняющиеся задачи обработчиков; когда он возвращается, обработка завершена.

## Ассерты исходящих

```python
bot.replies                # все исходящие (список SentMessage)
bot.last_reply.text        # текст последнего ответа
bot.replies_to("123")      # фильтр по цели
bot.clear_replies()        # изоляция ассертов между фазами
bot.assert_replied()                       # есть хотя бы одно исходящее
bot.assert_replied(contains="签到", to="123")
bot.assert_not_replied()                   # исходящих нет вообще
bot.assert_reply_contains("签到成功")       # есть исходящее с заданным текстом
await bot.wait_for_reply(timeout=2)        # ждать появления асинхронного ответа
```

Поля `SentMessage`: `text` (первый text-сегмент), `segments` (полные сегменты сообщения), `target_type` / `target_id` / `bot_id` (контекст отправки), `has_modifier("at")` и т.д.

## Загрузка модулей

```python
await bot.load_module("MyModule")   # имя зарегистрированного модуля (нужно обнаружение entry-point через sdk.init() фреймворка)
await bot.load_module(MyModule)     # или подкласс BaseModule (авто register + load, рекомендуется)
await bot.unload_module("MyModule")
```

Команды / обработчики событий, зарегистрированные внутри `on_load`, принадлежат модулю и автоматически очищаются при выгрузке, поэтому можно прямо ассертировать «после выгрузки команда не срабатывает».
Внимание: строковая форма **не сканирует entry points** (TestBot не инициализирует поток обнаружения фреймворка); она работает только когда модуль уже зарегистрирован. Для тестирования модуля с мягкой зависимостью передавайте объект класса напрямую (или сами сделайте `module.register`, затем передайте имя).

## Подмена зависимостей

```python
with bot.patch_dependency(get_session, fake_session) as mock:
    await bot.dispatch(create_command_event("query"))
    assert mock.called
```

Подменяется функция, на которую ссылаются объявления `Depends(get_session)` в реестре команд; при выходе из with оригинал автоматически восстанавливается.

## Переопределение конфигурации

```python
bot = TestBot(prefix="//", config={
    "ErisPulse.event.command.case_sensitive": False,
    "MyModule.api_key": "test-key",     # конфигурация модуля (читается через self.cfg)
})
```

Переопределения внедряются через слой конфигурации в памяти; префиксы команд и подобное вступают в силу немедленно через горячую перезагрузку. Два замечания:

1. **Сохранение на диск**: переопределения следуют политике отложенной записи фреймворка (по умолчанию около 5 секунд) и попадают в `config/config.toml` в cwd — добавьте `config/` в `.gitignore` репозитория тестируемого проекта.
2. **Конфликт с записью конфигурации модулем во время выполнения (известное ограничение)**: когда тестируемый модуль записывает конфигурацию целыми секциями (`self.cfg = ...`, например списки подписок) параллельно с этими точечными переопределениями, возникает проблема согласованности чтения/записи в SDK ConfigManager — чтение целой секции модулем может не увидеть переопределённое значение, а переопределение может быть перезаписано целой секцией при сбросе на диск (исправлено в SDK начиная с ErisPulse 2.9.0-dev.1; 2.8.x всё ещё затронута). Для кейсов с «записью конфигурации во время выполнения» на 2.8.x рекомендуется сбрасывать соответствующие секции конфигурации в fixture через запись целой секции.

## Цепочка решений диспетчеризации (отладка «почему команда не сработала»; требуется EP >= 2.9.0-dev)

```python
trace = await bot.dispatch(create_command_event("dailyx", user_id="123"))

trace.verdict        # executed / rejected / dropped / failed / no_match / passed
trace.explain()      # построчное причинное объяснение (текущий язык)
trace.command        # имя совпавшей команды (None при отсутствии совпадения)
trace.steps("cooldown")              # фильтр записей решений по стадии

trace.assert_executed("daily")  # ассерт выполнения (при провале прилагается полная причинная цепочка)
trace.assert_rejected()         # ассерт отказа решением класса прав
trace.assert_dropped()          # ассерт тихого сброса (кулдаун и т.п.)
trace.assert_no_match()         # ассерт отсутствия совпадения команды
```

Покрытые решения: проверка текста команды, совпадение команды (при промахе — подсказки по написанию), область действия, ACL пользователя, проверка мастера, функции прав, тихий сброс кулдауна, разбор аргументов, результат выполнения, вето middleware.
Точки решений встроены во фреймворк (`ErisPulse.Core.Event.trace`); в продакшене те же данные можно собирать через `start_dispatch_trace()`.

## pytest fixtures

- `testbot`: стандартный TestBot уровня function
- `make_testbot(**kwargs)`: фабрика с пользовательскими аргументами (`prefix` / `config` / `platform` / `bot_id` ...)

Доступны автоматически после установки (entry point pytest11). Рекомендуется настроить `asyncio_mode = "auto"`.

## Разделение обязанностей с `tests/devs/test_adapter.py`

Этот пакет предназначен для **офлайн юнит- / интеграционных тестов** (без сети, MockAdapter перехватывает исходящие); для смоук-тестов против реальных платформ адаптеров используйте комплексный тестовый фреймворк `tests/devs/test_adapter.py` в основном репозитории фреймворка.

## Подробная документация

- [docs/en/api.md](docs/en/api.md): полный справочник API TestBot
- [docs/en/compatibility.md](docs/en/compatibility.md): матрица совместимости версий, поведение деградации и известные ограничения
- [docs/zh-CN](docs/zh-CN/README.md): документация на упрощённом китайском

## License

MIT