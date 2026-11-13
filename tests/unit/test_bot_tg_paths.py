"""Опрос Telegram и слушатель вебхука гостевого экземпляра в `bot/tg/`.

Что стережём: прежние пути `awgbot/runtime/{pollctl,webhook}` отдают ТЕ ЖЕ модули, что новые
(подмена атрибута по прежнему имени доходит до кода), в каком бы порядке их ни импортировали;
имена журнала — прежние; то, чего боту импортировать нельзя (исполнитель кортежей резерва,
хранилище гостя), ставит прежний путь и берёт в момент обращения — подмена у источника видна;
исполнитель канала прежним путём попадает в тот же опрос; посредник запросов опроса — по
протоколу вызова сессии, без базового класса библиотеки, и сессия зовёт его; `bot/tg` при
загрузке не тянет прежний слой.

Цена ошибки: копия на прежнем месте разъезжается с новой — сроки опроса, подменённые стендом и
тестами по прежнему имени, перестают действовать; отметка пульта не снимается, потому что
исполнитель кортежей не найден; гость не находит файл вебхука; отказ 409 не останавливает опрос;
бот при импорте тянет базу и службу хоста, а журнал на хостах меняет имена строк, по которым их
ищут.
"""
from __future__ import annotations

import importlib
import pathlib
import subprocess
import sys
import types

import pytest

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]

PAIRS = (("pollctl", "poll"), ("webhook", "webhook"))
LOGGERS = {"poll": "awgbot.runtime.pollctl", "webhook": "awgbot.runtime.webhook"}
OLD_LAYER = ("awgbot.runtime", "awgbot.domain", "awgbot.infra", "awgbot.util", "awgbot.agent")


def _old(name: str):
    return importlib.import_module(f"awgbot.runtime.{name}")


def _new(name: str):
    return importlib.import_module(f"awgbot.bot.tg.{name}")


def _python(src: str) -> str:
    r = subprocess.run([sys.executable, "-c", src], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


# ── те же модули ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_the_old_path_is_the_same_module(old, new):
    import awgbot.runtime as runtime
    assert _old(old) is _new(new)
    assert getattr(runtime, old) is _new(new), "атрибут пакета runtime — тоже новый модуль"


@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_either_import_order_gives_one_module(old, new):
    """Чистый процесс: сначала новый путь, потом прежний — и наоборот; модуль один."""
    first_new = (f"import awgbot.bot.tg.{new} as a, awgbot.runtime.{old} as b, awgbot.runtime.{old} as c\n"
                 "print(a is b is c)\n")
    first_old = f"import awgbot.runtime.{old} as b, awgbot.bot.tg.{new} as a\nprint(a is b)\n"
    assert _python(first_new) == "True"
    assert _python(first_old) == "True"


def test_a_patch_by_the_old_name_is_seen_by_the_new_module(monkeypatch):
    monkeypatch.setattr(_old("pollctl"), "RECHECK_S", 7)
    monkeypatch.setattr(_old("webhook"), "WATCH_SECONDS", 11)
    assert (_new("poll").RECHECK_S, _new("webhook").WATCH_SECONDS) == (7, 11)


async def test_the_channel_executor_asks_the_same_polling_module(monkeypatch):
    """Исполнитель канала (прежний путь) берёт getWebhookInfo у опроса прежним именем — это тот
    же модуль: подмена на новом месте видна мосту."""
    from awgbot.runtime import tgexec
    asked = []

    async def info(bot, why):
        asked.append(why)
        return {"url": "", "pending_update_count": 0, "last_error_date": 0, "last_error_message": ""}
    monkeypatch.setattr(_new("poll"), "webhook_info", info)
    bridge = tgexec.Bridge(object(), None, None, "DUMMY")
    coro = None

    def run(coro_fn, fallback):
        nonlocal coro
        coro = coro_fn()
        return fallback
    object.__setattr__(bridge, "_run", run)              # запись заморожена: мост без цикла, корутина — тесту
    bridge.webhook_info()
    assert await coro is not None and asked == ["DUMMY"]


@pytest.mark.parametrize("new", sorted(LOGGERS))
def test_journal_names_stay(new):
    assert _new(new).log.name == LOGGERS[new]


# ── то, что ставит прежний путь ─────────────────────────────────────────────

async def test_the_pult_actions_reach_the_reserve_executor_looked_up_at_call_time(monkeypatch):
    from awgbot.runtime import rsvactions
    _old("pollctl")
    ran = []

    async def run(acts):
        ran.append(acts)
    monkeypatch.setattr(rsvactions, "run", run)
    svc = types.SimpleNamespace(reserve_pult_webhook_back=lambda: [("DUMMY",)])
    ctl = _new("poll").PollControl(None, types.SimpleNamespace(), svc)
    await ctl._pult_handed()
    assert ran == [[("DUMMY",)]]


def test_the_guest_storage_is_looked_up_at_call_time(monkeypatch, tmp_path):
    from awgbot.infra import rsvzone
    _old("webhook")
    conf = tmp_path / "hook.json"
    pool = tmp_path / "pool.json"
    seen = []

    def read_json(path):
        seen.append(path)
        if path == conf:
            return {"port": 8443, "path": "DUMMY", "secret": "DUMMY", "cert": "c", "key": "k", "host": "192.0.2.1"}
        return {"pool": ["198.51.100.0/24"]}
    monkeypatch.setattr(rsvzone, "read_json", read_json)
    monkeypatch.setattr(rsvzone, "WEBHOOK_FILE", conf)
    monkeypatch.setattr(rsvzone, "TG_POOL_FILE", pool)
    wh = _new("webhook")
    assert wh.load_conf().url == "https://192.0.2.1:8443/DUMMY"
    assert wh.load_pool() == ["198.51.100.0/24"]
    assert seen == [conf, pool], "пути файлов — из хранилища в момент вызова"


# ── посредник запросов ──────────────────────────────────────────────────────

async def test_the_request_watch_is_called_by_the_session_and_stops_polling_on_a_webhook_conflict():
    """Посредник регистрируется в настоящей сессии aiogram и зовётся её цепочкой: последний номер
    обновления запоминается, отказ 409 «webhook is active» останавливает опрос."""
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.exceptions import TelegramConflictError
    from aiogram.methods import GetMe, GetUpdates

    session = AiohttpSession()
    bot = types.SimpleNamespace(session=session)
    ctl = _new("poll").PollControl(None, bot, types.SimpleNamespace())
    assert len(session.middleware) == 1
    seen = []
    ctl.conflict = seen.append

    async def updates(bot_, method):
        return [types.SimpleNamespace(update_id=41), types.SimpleNamespace(update_id=42)]
    await session.middleware.wrap_middlewares(updates)(bot, GetUpdates())
    assert ctl.last_update_id == 42

    async def other(bot_, method):
        return "ok"
    assert await session.middleware.wrap_middlewares(other)(bot, GetMe()) == "ok"

    async def conflict(bot_, method):
        raise TelegramConflictError(method=method, message="Conflict: terminated by setWebhook, webhook is active")
    with pytest.raises(TelegramConflictError):
        await session.middleware.wrap_middlewares(conflict)(bot, GetUpdates())
    assert len(seen) == 1
    await session.close()


# ── граница части ───────────────────────────────────────────────────────────

def test_the_bot_tg_package_loads_without_the_old_layer():
    out = _python("import sys\nimport awgbot.bot.tg.poll, awgbot.bot.tg.webhook\n"
                  f"print(sorted(m for m in sys.modules if m.startswith({OLD_LAYER!r})))\n")
    assert out == "[]", out
