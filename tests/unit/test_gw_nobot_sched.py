"""Планировщик шлюза с доставкой без бота (runtime/scheduler/gateway.py, prevdata.py,
runtime/guestlink.py): названа доставка — такты резерва и кворума, которые ещё отдают
уведомления, отдают их ей (такт монитора, списки и уборка снимка говорят событиями
очереди и не доставляют ничего), такт монитора зовёт повтор неушедшего, снимков
списков сообщений нет; не названа — прежняя доставка ботом и прежний набор заданий.
Пакет планировщика при импорте бота не тянет: доставка ботом берётся при первом обращении.

Цена ошибки: задание, забывшее доставку, — уведомление шлюза без бота уходит в бот,
которого нет (и тянет aiogram в процесс); повтор не на такте монитора — письмо,
не ушедшее при лежащем выходе, не уходит никогда.
"""
from __future__ import annotations

import types

import pytest

from awgbot.bot import notifier
from awgbot.common import config
from awgbot.runtime import guestlink, linkclient
from awgbot.runtime import scheduler as sched
from awgbot.runtime.scheduler import prevdata as sched_prevdata

pytestmark = pytest.mark.unit


class _Box:
    def __init__(self) -> None:
        self.got: list = []
        self.resent = 0

    async def send(self, notes) -> None:
        self.got.append(list(notes or []))

    async def resend(self) -> None:
        self.resent += 1


def _svc(**kw):
    """Тактам, которые говорят событиями, отдавать нечего: что бы они ни вернули, доставки нет."""
    base = dict(monitor_tick=lambda: ["DUMMY-monitor"], lan_lists_update=lambda: ["DUMMY-lists"],
                agent=types.SimpleNamespace(events="DUMMY-queue", kernel="DUMMY-kernel"))
    base.update(kw)
    return types.SimpleNamespace(**base)


@pytest.fixture()
def quiet(monkeypatch):
    monkeypatch.setattr(config, "ROLE", "gateway")

    async def idle(*a, **k):
        return None
    monkeypatch.setattr(linkclient, "on_tick", idle)

    async def no_bot(*a, **k):
        raise AssertionError("доставка ботом у шлюза без бота")
    monkeypatch.setattr(notifier, "send_notifications", no_bot)


def _jobs(services, bot, **kw):
    scheduler = sched.setup_gateway_scheduler(services, bot, **kw)
    try:
        return {j.id: j.func for j in scheduler.get_jobs()}
    finally:
        scheduler.shutdown(wait=False)                    # до первой уступки циклу: задания сами не идут


async def test_every_job_delivers_through_the_named_delivery_and_the_monitor_resends(quiet, monkeypatch):
    box = _Box()
    from awgbot.domain.selfupdate import prevdata
    swept: list = []
    monkeypatch.setattr(prevdata, "sweep_notes", lambda events: swept.append(events) or ["DUMMY-prev"])
    ticks: list = []

    async def tick(services, bot=None, *, send=None):
        ticks.append(("tick", bot, send))

    async def quorum_tick(services, bot=None, *, send=None):
        ticks.append(("quorum", bot, send))
    monkeypatch.setattr(guestlink, "tick", tick)
    monkeypatch.setattr(guestlink, "quorum_tick", quorum_tick)
    lists: list = []
    jobs = _jobs(_svc(lan_lists_update=lambda: lists.append(1) or []), None, send=box.send, resend=box.resend)
    assert not [j for j in jobs if j.startswith("listsnap")], "снимки списков сообщений без бота"
    await jobs["gw_monitor"]()
    assert box.got == [] and box.resent == 1, "такт монитора не повторил неушедшее или доставил прежним путём"
    await jobs["gw_lan_lists"]()
    await jobs["prev_data_sweep"]()
    # замечание о списках и уборка снимка — событиями очереди: заданиям доставлять нечего
    assert lists == [1] and swept == ["DUMMY-queue"] and box.got == []
    await jobs["gw_reserve_tick"]()
    await jobs["gw_quorum_tick"]()
    assert ticks == [("tick", None, box.send), ("quorum", None, box.send)]


async def test_a_failing_resend_does_not_stop_the_monitor_tick(quiet, monkeypatch):
    box = _Box()

    async def boom() -> None:
        raise RuntimeError("DUMMY")
    linked: list = []

    async def on_tick(services):
        linked.append(1)
    monkeypatch.setattr(linkclient, "on_tick", on_tick)
    jobs = _jobs(_svc(), None, send=box.send, resend=boom)
    await jobs["gw_monitor"]()                           # исключение — в журнал, такт идёт дальше
    assert linked == [1] and box.got == []


async def test_without_a_named_delivery_the_bot_delivers_as_before(monkeypatch):
    monkeypatch.setattr(config, "ROLE", "gateway")
    sent: list = []

    async def by_bot(bot, notes):
        sent.append((bot, list(notes or [])))
    monkeypatch.setattr(notifier, "send_notifications", by_bot)
    monkeypatch.setattr(sched, "send_notifications", by_bot)

    async def idle(*a, **k):
        return None
    monkeypatch.setattr(linkclient, "on_tick", idle)
    from awgbot.domain.selfupdate import prevdata
    monkeypatch.setattr(prevdata, "sweep_notes", lambda events: ["DUMMY-prev"])
    ticks: list = []

    async def tick(services, bot=None, **kw):
        ticks.append((bot, kw))
    monkeypatch.setattr(guestlink, "tick", tick)
    bot = object()
    jobs = _jobs(_svc(), bot)
    assert {"listsnap_nightly", "listsnap_startup"} <= set(jobs), "с ботом снимки списков пропали"
    await jobs["gw_monitor"]()
    await jobs["prev_data_sweep"]()
    await jobs["gw_reserve_tick"]()
    assert sent == [], "такт монитора или уборка снимка доставили прежним путём"
    assert ticks == [(bot, {})], "такт резерва с ботом зовётся не по-прежнему"


async def test_the_prev_sweep_gives_its_build_queue_to_the_tact(monkeypatch):
    swept: list = []
    from awgbot.domain.selfupdate import prevdata
    monkeypatch.setattr(prevdata, "sweep_notes", lambda events: swept.append(events) or [])
    added: dict = {}

    class _S:
        def add_job(self, fn, *a, **k):
            added[k["id"]] = fn
    sched_prevdata.add_prev_sweep(_S(), "DUMMY-queue")
    await added["prev_data_sweep"]()
    assert swept == ["DUMMY-queue"]


# ── гостевой канал шлюза ─────────────────────────────────────────────────────

async def test_the_guest_channel_without_a_bot_skips_the_bot_session(monkeypatch):
    """Заметки о резерве — события очереди событий агента: действия уведомления у гостевого канала
    больше нет, а обход Telegram без бота сессию Bot API не трогает."""
    box = _Box()
    monkeypatch.setattr(guestlink, "_bot", None)
    monkeypatch.setattr(guestlink, "_send", box.send)
    from awgbot.infra.gwguard import rsv as rsvlink
    runs: list = []
    monkeypatch.setattr(rsvlink, "run", lambda *a: runs.append(a))
    await guestlink.run_actions(types.SimpleNamespace(), [("notify", ["DUMMY"]), ("tg", "on")])
    assert box.got == [] and runs == [("tg", "on")]
    await guestlink.shutdown()
    assert guestlink._send is None, "доставка остановленного входа осталась следующему"


async def test_the_scheduler_package_takes_the_bot_delivery_only_when_asked():
    import subprocess
    import sys
    from pathlib import Path
    code = ("import sys\nimport awgbot.runtime.scheduler as s\nprint('aiogram' in sys.modules)\n"
            "s.send_notifications\nprint('aiogram' in sys.modules)\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[2], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.split() == ["False", "True"], r.stdout
