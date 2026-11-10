"""Агент: уборка снимка данных прежней версии по сроку — фасад
(`infra/updates/install.py: prev_sweep`), такт (`domain/selfupdate/prevdata.py`)
и его задание в планировщиках сервера AWG и шлюза
(`runtime/scheduler/prevdata.py`).

Служба хоста — в том же процессе над подставным хостом (`core_inproc`): ответ
установщика — строка его stdout.

Цена ошибки:
- уведомление ушло не при `dropped` — ложное «`awg-bot rollback` больше
  недоступен», пока снимок цел;
- при `dropped` его нет — администратор узнаёт об этом, набрав команду;
- уведомление со звуком — сводка, ради которой будить некого;
- отказ службы хоста стал уведомлением или уронил задание;
- гостевой экземпляр дошёл до службы хоста — убрал снимок хоста резерва;
- задание без джиттера — маячок по расписанию; задание у гостя.
"""
from __future__ import annotations

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update.model import PrevData
from awgbot.domain.notices.updates import prev_data_dropped
from awgbot.domain.selfupdate import prevdata
from awgbot.infra import updates
from awgbot.infra.updates import install
from awgbot.proto.errors import ApiError
from awgbot.runtime import scheduler as sch
from awgbot.runtime.scheduler import prevdata as job

pytestmark = pytest.mark.unit

SWEEP = (AWG_BOT, "__prev_data_sweep")
TEXT = "Снимок данных v4.2.0 убран: прошло 7 дней после обновления — <code>awg-bot rollback</code> больше недоступен"
REFUSED = "уборка снимка данных: служба хоста отказала"


def _says(core_inproc, line: str) -> None:
    core_inproc.host.on(SWEEP, Done(0, line + "\n", ""))


def _sweeps(core_inproc) -> int:
    return core_inproc.host.commands().count(SWEEP)


class _Bot:
    """Бот, который помнит и звук отправки."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, str, bool]] = []

    async def send_message(self, chat_id, text, reply_markup=None, disable_notification=None, **kw):
        self.sent.append((chat_id, text, bool(disable_notification)))


def _scheduled(bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=config.TZ)
    job.add_prev_sweep(scheduler, bot)
    return scheduler


# ── текст ────────────────────────────────────────────────────────────────────

def test_the_notice_text_is_exact():
    """Команда — моноширинным, точки в конце нет; версия — с буквой v, как бы её ни записал установщик."""
    assert prev_data_dropped("4.2.0") == prev_data_dropped("v4.2.0") == TEXT
    assert not TEXT.endswith(".") and "<code>awg-bot rollback</code>" in TEXT
    assert prev_data_dropped("") == ("Снимок данных убран: прошло 7 дней после обновления — "
                                     "<code>awg-bot rollback</code> больше недоступен")


# ── фасад ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line, want", [
    ("none", PrevData("none", "", 0)), ("busy", PrevData("busy", "", 0)),
    ("pending 4.2.0", PrevData("pending", "4.2.0", 0)), ("kept 4.2.0 1794000000", PrevData("kept", "4.2.0", 1794000000)),
    ("dropped 4.2.0", PrevData("dropped", "4.2.0", 0)),
])
def test_the_facade_asks_the_host_service_and_returns_its_model(core_inproc, line, want):
    _says(core_inproc, line)
    assert updates.prev_sweep() == want
    assert core_inproc.calls == ["update.prev_sweep"] and core_inproc.installer() == [["__prev_data_sweep"]]


def test_the_guest_instance_is_refused_before_the_host_service(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    with pytest.raises(updates.UpdateError) as ei:
        updates.prev_sweep()
    assert str(ei.value) == install.GUEST_REFUSED
    assert core_inproc.calls == [] and core_inproc.host.events == []


@pytest.mark.parametrize("answer", [Done(1, "", "нужен root"), Done(0, "что-то иное\n", ""),
                                    ApiError("failed", {"cmd": "awg-bot", "why": "timeout", "tail": ""})],
                         ids=["code", "shape", "timeout"])
def test_a_refusal_of_the_host_service_is_an_update_error_in_words(core_inproc, answer):
    core_inproc.host.on(SWEEP, answer)
    with pytest.raises(updates.UpdateError) as ei:
        updates.prev_sweep()
    text = str(ei.value)
    assert text.startswith(REFUSED) and "awg-bot" in text, text
    assert "core" not in text.lower(), f"слово core дошло до человека: {text}"


def test_an_absent_host_service_is_said_without_its_name():
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError

    class Gone:
        via = "core"

        def call(self, *a, **k):
            raise RemoteError("unavailable", {"why": "absent"}, via="core")
    coreclient.use(Gone())
    with pytest.raises(updates.UpdateError) as ei:
        updates.prev_sweep()
    assert str(ei.value) == f"{REFUSED} (unavailable, absent)"


# ── такт ─────────────────────────────────────────────────────────────────────

def test_a_dropped_snapshot_is_one_silent_notice_to_the_administrator(core_inproc, caplog):
    _says(core_inproc, "dropped 4.2.0")
    with caplog.at_level("INFO", logger="awgbot.selfupdate"):
        (note,) = prevdata.sweep_notes()
    assert (note.tg_id, note.text) == (config.ADMIN_ID, TEXT)
    assert note.silent is True and note.force_sound is False and note.critical is False
    assert _sweeps(core_inproc) == 1
    assert "убран по сроку" in caplog.text


@pytest.mark.parametrize("line", ["none", "busy", "pending 4.2.0", "kept 4.2.0 1794000000"])
def test_every_other_state_is_silence(core_inproc, caplog, line):
    _says(core_inproc, line)
    with caplog.at_level("WARNING", logger="awgbot.selfupdate"):
        assert prevdata.sweep_notes() == []
    assert _sweeps(core_inproc) == 1
    assert not [r for r in caplog.records if r.name == "awgbot.selfupdate"]


@pytest.mark.parametrize("answer", [Done(1, "", "нужен root"), Done(0, "dropped\n", ""),
                                    ApiError("failed", {"cmd": "awg-bot", "why": "timeout", "tail": ""})],
                         ids=["code", "shape", "timeout"])
def test_a_refusal_of_the_host_service_is_a_log_line_not_a_notice(core_inproc, caplog, answer):
    core_inproc.host.on(SWEEP, answer)
    with caplog.at_level("WARNING", logger="awgbot.selfupdate"):
        assert prevdata.sweep_notes() == []
    assert "уборка по сроку не прошла — повтор следующим тактом" in caplog.text
    assert "служба хоста отказала" in caplog.text


def test_the_guest_instance_sweeps_nothing_and_notifies_nobody(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    assert prevdata.sweep_notes() == []
    assert core_inproc.calls == []


# ── задание планировщика ─────────────────────────────────────────────────────

async def test_the_job_sends_the_notice_without_sound_even_outside_quiet_hours(core_inproc, monkeypatch):
    from awgbot.bot import notifier
    monkeypatch.setattr(notifier, "_silent_now", lambda force_sound: False)      # не тихие часы
    _says(core_inproc, "dropped 4.2.0")
    bot = _Bot()
    await _scheduled(bot).get_job("prev_data_sweep").func()
    assert bot.sent == [(config.ADMIN_ID, TEXT, True)]


@pytest.mark.parametrize("line", ["none", "busy", "pending 4.2.0", "kept 4.2.0 1794000000"])
async def test_the_job_is_silent_on_every_other_state(core_inproc, line):
    _says(core_inproc, line)
    bot = _Bot()
    await _scheduled(bot).get_job("prev_data_sweep").func()
    assert bot.sent == [] and _sweeps(core_inproc) == 1


async def test_a_refusal_leaves_the_job_alive_and_the_next_tick_asks_again(core_inproc, caplog):
    core_inproc.host.on(SWEEP, Done(1, "", "нужен root"))
    bot = _Bot()
    run = _scheduled(bot).get_job("prev_data_sweep").func
    with caplog.at_level("WARNING"):
        await run()
    assert bot.sent == [] and "повтор следующим тактом" in caplog.text
    _says(core_inproc, "dropped 4.2.0")
    await run()
    assert [text for _, text, _ in bot.sent] == [TEXT] and _sweeps(core_inproc) == 2


async def test_a_failing_send_is_a_log_line_not_a_crash(core_inproc, monkeypatch, caplog):
    async def boom(bot, notes):
        raise RuntimeError("Telegram недоступен")
    monkeypatch.setattr(sch, "send_notifications", boom)
    _says(core_inproc, "dropped 4.2.0")
    with caplog.at_level("WARNING", logger="awgbot.scheduler"):
        await _scheduled(_Bot()).get_job("prev_data_sweep").func()
    assert "prev_data_sweep: Telegram недоступен" in caplog.text


def test_the_job_is_daily_with_jitter_in_the_zone_of_the_bot():
    t = _scheduled(_Bot()).get_job("prev_data_sweep").trigger
    assert isinstance(t, CronTrigger)
    fields = {f.name: str(f) for f in t.fields}
    assert (fields["hour"], fields["minute"], fields["day"], fields["day_of_week"]) == ("5", "15", "*", "*")
    assert t.jitter == job.PREV_SWEEP_JITTER == sch.PREV_SWEEP_JITTER == 1800
    assert str(t.timezone) == str(config.TZ)


async def test_the_server_and_the_gateway_have_the_job_and_the_guest_does_not(services, db, fake_bot, monkeypatch,
                                                                              tmp_path):
    from tests.conftest import restore_settings
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    main = sch.setup_scheduler(services, fake_bot, db)
    guest = sch.setup_guest_scheduler(services, fake_bot, db)
    monkeypatch.setattr(config, "ROLE", "gateway")
    gdb = Database(tmp_path / "gw.db")
    gdb.init_schema()
    gw = sch.setup_gateway_scheduler(GatewayServices(gdb), fake_bot)
    try:
        for who, scheduler in (("сервер AWG", main), ("шлюз", gw)):
            found = scheduler.get_job("prev_data_sweep")
            assert found is not None, f"{who}: уборки снимка данных нет — снимок лежит до следующего обновления"
            assert found.trigger.jitter == 1800 and found.max_instances == 1 and found.coalesce is True
        assert guest.get_job("prev_data_sweep") is None, "гость убирает снимок хоста резерва"
    finally:
        for scheduler in (main, guest, gw):
            if scheduler.running:
                scheduler.shutdown(wait=False)
        restore_settings()
        gdb.close()
