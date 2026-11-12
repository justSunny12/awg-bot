"""Суточная уборка журнала действий и исходов действий на шлюзе
(awgbot/runtime/scheduler/actpurge.py): пишет их сокет агента шлюза, а задания
`purge_history`, которое убирает их на сервере AWG, у шлюза нет.

Цена ошибки: без уборки таблицы журнала и исходов на шлюзе только растут (годы
работы на карте памяти); уборка, снявшая свежее, — действие терминала потом не
найти, а повтор команды после обрыва исполняется второй раз; сбой одной уборки,
оставивший без второй, — половина таблиц растёт молча; задания нет в
планировщике шлюза — всё перечисленное сразу.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from apscheduler.triggers.cron import CronTrigger

from awgbot.agent import serve
from awgbot.agent.kernel import actlog, idem
from awgbot.common import config
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from awgbot.runtime.scheduler import actpurge
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit import test_gw_id1_admin as _id1

pytestmark = pytest.mark.integration

conf_dir, svc, host, env_file = _apply.conf_dir, _apply.svc, _apply.host, _id1.env_file
ROOT = "cli:root"


def _answer(s, key: str) -> None:
    """Ответ на вопрос об администраторах шлюза с терминала — строка журнала и исход под ключом."""
    asked = _id1._asked(s, [_id1.tg("222")])
    session = Session("cli")
    session.part, session.greeted = "cli", True
    got = serve.dispatcher(s.agent).handle(
        session, Request("gw.answer", {"section": "admin", "server_print": asked, "accept": False}, Meta(ROOT, idem=key), 1))[0]
    assert got.error is None, got.error


def _rows(s, table: str) -> int:
    with s.agent.kernel.tx() as cur:
        return int(cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _age(s, days: int) -> None:
    """Состарить обе таблицы: журнал — на `days` дней назад, исходы — за срок хранения."""
    old = actlog.stamp(datetime.now(timezone.utc) - timedelta(days=days))
    with s.agent.kernel.tx() as cur:
        cur.execute("UPDATE action_log SET at = ?", (old,))
        cur.execute("UPDATE kernel_idem SET expires = ?", (int(time.time()) - 5,))


def test_fresh_rows_stay_and_old_ones_go(svc, host, env_file):
    _answer(svc, "DUMMY-key-1")
    assert _rows(svc, "action_log") == 1 and _rows(svc, "kernel_idem") == 1
    actpurge.purge(svc)
    assert _rows(svc, "action_log") == 1 and _rows(svc, "kernel_idem") == 1, "свежее уборка не трогает"
    _age(svc, int(config.HISTORY_ACTION_LOG_DAYS) + 2)
    actpurge.purge(svc)
    assert _rows(svc, "action_log") == 0 and _rows(svc, "kernel_idem") == 0


@pytest.mark.parametrize("broken, left", [("ActionLog", "action_log"), ("DbIdem", "kernel_idem")])
def test_a_failure_of_one_sweep_does_not_cancel_the_other(svc, host, env_file, monkeypatch, caplog, broken, left):
    _answer(svc, "DUMMY-key-2")
    _age(svc, int(config.HISTORY_ACTION_LOG_DAYS) + 2)

    def refuse(self, *a, **kw):
        raise RuntimeError("DUMMY отказ")

    monkeypatch.setattr(getattr(actlog if broken == "ActionLog" else idem, broken), "purge", refuse)
    actpurge.purge(svc)                                   # не бросает
    other = "kernel_idem" if left == "action_log" else "action_log"
    assert _rows(svc, left) == 1 and _rows(svc, other) == 0
    assert "gw_actions_purge" in caplog.text and "DUMMY отказ" in caplog.text


async def test_the_gateway_scheduler_has_the_job_and_the_job_sweeps(svc, host, env_file, monkeypatch):
    from awgbot.runtime import scheduler as sch
    monkeypatch.setattr(config, "ROLE", "gateway")
    _answer(svc, "DUMMY-key-3")
    _age(svc, int(config.HISTORY_ACTION_LOG_DAYS) + 2)
    scheduler = sch.setup_gateway_scheduler(svc, object())
    try:
        job = scheduler.get_job("gw_actions_purge")
        assert job is not None, "у шлюза нет уборки журнала действий"
        assert isinstance(job.trigger, CronTrigger), "уборка — раз в сутки"
        run = job.func
    finally:
        scheduler.shutdown(wait=False)                    # до первой уступки циклу: остальные задания шлюза не идут
    await run()
    assert _rows(svc, "action_log") == 0 and _rows(svc, "kernel_idem") == 0
