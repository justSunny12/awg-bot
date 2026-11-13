"""Сессия Bot API и исполнитель канала Telegram в `bot/tg/`.

Что стережём: прежние пути `awgbot/runtime/{tgsession,tgexec}` отдают ТЕ ЖЕ модули, что новые
`awgbot/bot/tg/{session,exec}`, в каком бы порядке их ни импортировали; подмена атрибута по
прежнему имени (`make`, `RETRY_PAUSE_S`, `BRIDGE_S`, `Telegram`, `SvcPorts`) доходит до кода;
то, что строит модуль агента и пишет в хранилище гостя (`SvcPorts`, `channel`, `prepare`), ставит
модулю прежний путь — прежние вызывающие и ленивые имена примесей находят его там же; ленивые
импорты остаются ленивыми (опрос — в момент вопроса getWebhookInfo, хранилище гостя — в момент
отметки, сессия у проверки токена шлюза — в момент проверки); имена журнала прежние; части
`bot/tg` при загрузке не тянут прежний слой.

Цена ошибки: копия на прежнем месте разъезжается с новой — сроки моста и повтора соединения,
подменённые стендом и тестами по прежнему имени, перестают действовать, мост ждёт сессию по
другим срокам; гость не получает «принимать можно», потому что `prepare` не найден по ленивому
имени; бот при импорте тянет базу и службу хоста; строки журнала на хостах меняют имена, по
которым их ищут.
"""
from __future__ import annotations

import ast
import importlib
import pathlib
import subprocess
import sys
import types

import pytest

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]

PAIRS = (("tgsession", "session"), ("tgexec", "exec"))
LOGGERS = {"session": "awgbot.tgsession", "exec": "awgbot.runtime.tgexec"}
OLD_LAYER = ("awgbot.runtime", "awgbot.domain", "awgbot.infra", "awgbot.util")
# договор модуля канала Telegram — единственное из агента, что нужно исполнителю (типы порта)
AGENT_CONTRACT = {"awgbot.agent", "awgbot.agent.channels", "awgbot.agent.channels.telegram",
                  "awgbot.agent.channels.telegram.model"}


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
    """Чистый процесс: сначала новый путь, потом прежний (дважды) — и наоборот; модуль один."""
    first_new = (f"import awgbot.bot.tg.{new} as a, awgbot.runtime.{old} as b, awgbot.runtime.{old} as c\n"
                 "print(a is b is c)\n")
    first_old = f"import awgbot.runtime.{old} as b, awgbot.bot.tg.{new} as a\nprint(a is b)\n"
    assert _python(first_new) == "True"
    assert _python(first_old) == "True"


def test_the_executor_gets_the_channel_assembly_whichever_path_came_first():
    """Новый путь первым, прежний следом: сборка модуля канала стоит на модуле — прежние
    вызывающие и ленивое имя `('awgbot.runtime.tgexec', 'prepare')` её находят."""
    out = _python("import importlib\nimport awgbot.bot.tg.exec as a\nimport awgbot.runtime.tgexec\n"
                  "print(all(hasattr(a, n) for n in ('SvcPorts', 'channel', 'prepare', 'Telegram', 'PeerRef', "
                  "'Ready')), importlib.import_module('awgbot.runtime.tgexec').prepare.__module__)\n")
    assert out == "True awgbot.runtime.tgexec"


@pytest.mark.parametrize("new", sorted(LOGGERS))
def test_journal_names_stay(new):
    assert _new(new).log.name == LOGGERS[new]


# ── подмена по прежнему имени ───────────────────────────────────────────────

def test_a_patch_by_the_old_name_is_seen_by_the_new_module(monkeypatch):
    monkeypatch.setattr(_old("tgsession"), "RETRY_PAUSE_S", 0.01)
    monkeypatch.setattr(_old("tgexec"), "BRIDGE_S", 0.2)
    assert (_new("session").RETRY_PAUSE_S, _new("exec").BRIDGE_S) == (0.01, 0.2)


def test_the_bridge_waits_by_the_session_limits():
    """Срок моста выводится из сроков сессии нового места — тех же, что у прежнего имени."""
    s, x = _new("session"), _new("exec")
    assert x.tgsession is s is _old("tgsession")
    assert x.REQUEST_MAX_S == (s.ATTEMPTS - 1) * (s.CONNECT_S + s.RETRY_PAUSE_S) + s.TOTAL_S
    assert x.BRIDGE_S == x.REQUEST_MAX_S + 10.0


def test_renew_builds_through_make_patched_by_the_old_name(monkeypatch):
    built = []

    def make(*, ipv4_only=True):
        built.append(ipv4_only)
        return types.SimpleNamespace(middleware=types.SimpleNamespace(register=lambda mw: None))
    monkeypatch.setattr(_old("tgsession"), "make", make)
    _new("session").renew(object(), ipv4_only=False)
    assert built == [False]


def test_the_channel_assembly_takes_its_names_from_the_module_at_call_time(monkeypatch):
    tgexec = _old("tgexec")
    made = []

    class Chan:
        def __init__(self, **kw):
            made.append(kw)

        def prepare(self, peer):
            return ("ready", peer.name)
    monkeypatch.setattr(tgexec, "Telegram", Chan)
    monkeypatch.setattr(tgexec, "SvcPorts", lambda services: ("ports", services))
    assert isinstance(_new("exec").channel("EXEC", "SVC"), Chan)
    assert _new("exec").prepare("SVC") == ("ready", "")
    assert made == [{"executor": "EXEC", "ports": ("ports", "SVC")}, {"ports": ("ports", "SVC")}]


# ── ленивые импорты ─────────────────────────────────────────────────────────

def test_the_executor_and_the_session_load_without_the_old_layer_and_without_polling():
    """`bot/tg/{session,exec}` без прежнего слоя; из агента — только договор канала Telegram;
    опрос исполнитель берёт в момент вопроса getWebhookInfo, а не при загрузке."""
    out = _python("import sys\nimport awgbot.bot.tg.session, awgbot.bot.tg.exec\n"
                  f"print(sorted(m for m in sys.modules if m.startswith({OLD_LAYER!r})))\n"
                  "print(sorted(m for m in sys.modules if m.startswith('awgbot.agent')))\n"
                  "print('awgbot.bot.tg.poll' in sys.modules)\n")
    old, agent, poll = out.splitlines()
    assert old == "[]", old
    assert set(ast.literal_eval(agent)) <= AGENT_CONTRACT, agent
    assert poll == "False"


def test_the_gateway_token_check_takes_the_session_at_check_time():
    """Экран токена шлюза при импорте сессию не грузит: её берут в момент проверки."""
    out = _python("import sys\nimport awgbot.bot.handlers.settings.gwtoken\n"
                  "print(sorted(m for m in sys.modules if m in ('awgbot.bot.tg.session', 'awgbot.runtime.tgsession')))\n")
    assert out == "[]"


async def test_the_gateway_token_check_builds_by_make_patched_by_the_old_name(monkeypatch):
    import aiogram
    from awgbot.bot.handlers.settings import gwtoken
    sessions = []

    class Bot:
        def __init__(self, token, session=None):
            self.session = session

        async def get_me(self):
            return types.SimpleNamespace(id=42, username="gw_bot")

    class Session:
        async def close(self):
            pass

    def make():
        sessions.append(Session())
        return sessions[-1]
    monkeypatch.setattr(aiogram, "Bot", Bot)
    monkeypatch.setattr(_old("tgsession"), "make", make)
    me = await gwtoken._getme("123456789:DUMMYDUMMYDUMMYDUMMYDUMMY")   # noqa: SLF001
    assert (me.id, me.username) == (42, "gw_bot")
    assert len(sessions) == 1


async def test_the_executor_asks_polling_by_the_module_at_call_time(monkeypatch):
    """getWebhookInfo — у опроса в момент вопроса: подмена на прежнем имени опроса видна мосту."""
    asked = []

    async def info(bot, why):
        asked.append(why)
        return {"url": "", "pending_update_count": 0, "last_error_date": 0, "last_error_message": ""}
    monkeypatch.setattr(_old("pollctl"), "webhook_info", info)
    bridge = _new("exec").Bridge(object(), None, None, "DUMMY")
    coro = None

    def run(coro_fn, fallback):
        nonlocal coro
        coro = coro_fn()
        return fallback
    object.__setattr__(bridge, "_run", run)              # запись заморожена: мост без цикла, корутина — тесту
    bridge.webhook_info()
    assert await coro is not None and asked == ["DUMMY"]


def test_the_guest_mark_goes_to_the_storage_looked_up_at_call_time(monkeypatch):
    from awgbot.infra import rsvzone
    put = []
    monkeypatch.setattr(rsvzone, "guest_put", lambda key, value: put.append((key, value)))
    ports = _old("tgexec").SvcPorts(types.SimpleNamespace(reserve_set_poll=lambda word: put.append(("poll", word))))
    ports.allow()
    ports.mine()
    assert put == [("tg_take", "1"), ("poll", "mine")]
