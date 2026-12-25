"""Такты по часам (суточные, недельные, месячные) стоят в поясе показа и переставляются, когда он сменился.

Цена ошибки: пояс сменили из чата, а резервная копия, сброс трафика и проверка выпусков до перезапуска идут по
прежнему; периодические такты от смены пояса сбивают свой ход.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from awgbot.agent.engine import Engine as RealEngine
from awgbot.agent.kernel.sched import Daily, Every, Job, Monthly, Weekly
from awgbot.agent.roles import SERVER_ORDER
from awgbot.agent.settings.model import KERNEL_SETTINGS, TIMEZONE
from tests5.kit import DictConf

from . import _make

AT = datetime(2026, 1, 15, tzinfo=timezone.utc)
CLOCKED = [Job("traffic.reset", Monthly(1, 0), lambda: None), Job("updates.check", Weekly(0, 12), lambda: None),
           Job("updates.sweep", Daily(5, 15), lambda: None)]
POLL = Job("traffic.poll", Every(300), lambda: None)


class Engine:
    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []

    def add_job(self, func: Any, trigger: str, **kw: Any) -> None:
        self.added.append({**kw, "trigger": trigger})


def _offsets(added: list[dict[str, Any]]) -> dict[str, timedelta]:
    return {kw["id"]: kw["timezone"].utcoffset(AT) for kw in added if kw["trigger"] == "cron"}


def test_a_changed_zone_puts_the_clocked_jobs_again_and_leaves_the_periodic_ones():
    conf, engine = DictConf(KERNEL_SETTINGS), Engine()
    conf.tz_put("UTC+5")
    s = _make.sched(engine, conf, order=SERVER_ORDER, zone=TIMEZONE)
    s.add_all([*CLOCKED, POLL])
    names = {j.name for j in CLOCKED}
    assert _offsets(engine.added) == dict.fromkeys(names, timedelta(hours=5))
    engine.added.clear()
    conf.tz_put("UTC-3:30")
    s.setting_changed([TIMEZONE.key])
    assert _offsets(engine.added) == dict.fromkeys(names, -timedelta(hours=3, minutes=30))
    assert len(engine.added) == len(CLOCKED), "периодический такт поставлен заново — его ход сбит"


def test_another_setting_does_not_move_the_clocked_jobs():
    engine = Engine()
    s = _make.sched(engine, DictConf(KERNEL_SETTINGS), order=SERVER_ORDER, zone=TIMEZONE)
    s.add_all(CLOCKED)
    engine.added.clear()
    s.setting_changed(["app.history.retention_years"])
    assert engine.added == []


def test_the_next_run_of_the_real_engine_is_at_the_hour_of_the_new_zone():
    conf, engine = DictConf(KERNEL_SETTINGS), RealEngine(lambda: timezone.utc)
    conf.tz_put("UTC+5")
    s = _make.sched(engine, conf, order=SERVER_ORDER, zone=TIMEZONE)
    s.add_all([CLOCKED[2]])
    s.start()
    try:
        def at() -> str:
            when = engine._real.get_job("updates.sweep").next_run_time
            return when.astimezone(timezone.utc).strftime("%H:%M")
        assert at() == "00:15"
        conf.tz_put("UTC+2")
        s.setting_changed([TIMEZONE.key])
        assert at() == "03:15", "такт остался в поясе старта"
    finally:
        s.stop()
