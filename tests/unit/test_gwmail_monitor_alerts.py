"""Тревоги монитора в очереди писем шлюза без бота (runtime/gwmail.py).

Тревоги серий монитора (виды тревог `_STREAK_EVENTS`) он пересобирает сам каждый
такт, пока беда длится. Поэтому после перезапуска такие записи из сохранённой
очереди не поднимаются (снимаются строкой журнала с числом), а прочие письма
переживают перезапуск, как прежде. Пока тревога ждёт в очереди, новый такт
заменяет её подтверждение доставки, а не дописывает ещё одно: по доставке отметка
«тревога показана» пишется один раз. Письмо, ушедшее с такта повтора, получает
момент постановки в очередь; ушедшее сразу — нет.

Монитор здесь — настоящее правило серий прежнего слоя (`domain/alerts.streak_alert`)
над тем же состоянием, что очередь.

Цена ошибки: письмо «шлюз не выходит наружу» после перезагрузки, когда выход давно
вернулся, — без отбоя, с моментом отправки вместо момента события; сотни одинаковых
записей состояния на флеш шлюза по доставке после суток без почты.
"""
from __future__ import annotations

import json
import logging

import pytest

from awgbot.agent.gw.mon._alerts import _STREAK_EVENTS
from awgbot.common import config
from awgbot.domain import alerts
from awgbot.runtime import gwmail
from awgbot.util import timeutil
from tests.unit.test_gwmail import ADMIN, _note, _Svc

pytestmark = pytest.mark.unit

KEY = "egress"
ON, OFF, _VARIANT = _STREAK_EVENTS[KEY]
KEYS = (f"gwst_hi_{KEY}", f"gwst_lo_{KEY}", f"gwst_armed_{KEY}")
STREAK = 2


class _Box(_Svc):
    """Ящик, который запоминает момент постановки, переданный с письмом, и пишет
    журнал записей отметки «тревога показана»."""

    def __init__(self) -> None:
        super().__init__()
        self.queued: list[str | None] = []
        self.armed_writes: list[str] = []
        real = self.db.set_state

        def set_state(key: str, value: str) -> bool:
            if key == KEYS[2]:
                self.armed_writes.append(value)
            return real(key, value)
        self.db.set_state = set_state                       # type: ignore[method-assign]

    def email_send_alert(self, text: str, *, why: str = "", queued: str | None = None) -> None:
        super().email_send_alert(text, why=why)
        self.queued.append(queued)


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN)


@pytest.fixture()
def svc():
    return _Box()


def _tick(svc, bad: bool) -> list:
    """Такт монитора по одной серии: тревога — критичная, как у выхода наружу."""
    return alerts.streak_alert(svc.db, KEYS, bad, STREAK, "DUMMY-egress-down", "DUMMY-egress-up",
                               kind_on=ON, kind_off=OFF)


def _rows(svc) -> list[dict]:
    raw = svc.db.kv.get(gwmail.QUEUE_KEY)
    return json.loads(raw) if raw else []


async def _queued_alarm(svc) -> None:
    """Беда длится, выхода наружу нет: тревога собрана и ждёт в очереди."""
    box = gwmail.Mailbox(svc)
    svc.egress = None
    for _ in range(STREAK):
        await box.deliver(_tick(svc, True))
    assert [r["kind"] for r in _rows(svc)] == [ON] and svc.sent == []


# ── перезапуск ───────────────────────────────────────────────────────────────

async def test_after_a_restart_a_queued_monitor_alarm_is_not_lifted_and_the_drop_is_journaled(svc, caplog):
    await _queued_alarm(svc)
    caplog.set_level(logging.INFO, logger="awgbot.gwmail")
    box = gwmail.Mailbox(svc)
    assert box.pending() == 0 and _rows(svc) == [], "тревога монитора поднята из очереди или осталась на диске"
    said = [r for r in caplog.records if r.name == "awgbot.gwmail" and r.levelno == logging.INFO]
    assert [r.args for r in said] == [(1,)], [r.getMessage() for r in said]
    svc.egress = 3.0
    await box.resend()
    # беды больше нет: монитор отбоя не скажет (тревога не была показана) — и письма нет
    for _ in range(STREAK + 1):
        await box.deliver(_tick(svc, False))
    await box.resend()
    assert svc.sent == [], "письмо о беде, которой уже нет"


async def test_a_lasting_trouble_is_mailed_once_the_monitor_rebuilds_it(svc):
    await _queued_alarm(svc)
    box = gwmail.Mailbox(svc)
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == [], "письмо ушло до того, как монитор пересобрал тревогу"
    await box.deliver(_tick(svc, True))
    assert svc.sent == ["DUMMY-egress-down"] and svc.db.kv[KEYS[2]] == "1"
    await box.deliver(_tick(svc, True))
    assert svc.sent == ["DUMMY-egress-down"], "показанная тревога ушла второй раз"


@pytest.mark.parametrize("kind", sorted({f"{on}.{v}" if v else on for on, _off, v in _STREAK_EVENTS.values()}))
def test_every_monitor_alarm_kind_is_dropped_on_load(svc, kind):
    svc.db.kv[gwmail.QUEUE_KEY] = json.dumps([{"text": "DUMMY-alarm", "kind": kind, "at": timeutil.now_iso()}])
    assert gwmail.Mailbox(svc).pending() == 0


async def test_other_mail_survives_a_restart_next_to_a_dropped_alarm(svc):
    await _queued_alarm(svc)
    await gwmail.Mailbox(svc).deliver([_note("DUMMY-update", kind="evt_update", variant="done")])
    box = gwmail.Mailbox(svc)
    assert [r["text"] for r in _rows(svc)] == ["DUMMY-update"] and box.pending() == 1
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-update"]


# ── одно подтверждение на тревогу ────────────────────────────────────────────

async def test_a_hundred_ticks_with_an_undelivered_alarm_confirm_once(svc):
    box = gwmail.Mailbox(svc)
    svc.egress = None
    for _ in range(100):
        await box.deliver(_tick(svc, True))
    assert box.pending() == 1 and svc.armed_writes == []
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-egress-down"]
    assert svc.armed_writes == ["1"], f"отметок «тревога показана» по доставке: {len(svc.armed_writes)}"


async def test_other_notes_with_the_same_text_keep_every_confirmation(svc):
    box, got = gwmail.Mailbox(svc), []
    svc.egress = None
    for _ in range(3):
        await box.deliver([_note("DUMMY-same", kind="evt_update", variant="done", confirmed=got)])
    svc.egress = 3.0
    await box.resend()
    assert got == ["DUMMY-same"] * 3, "подтверждения прочих отправителей пропали"


# ── момент постановки ────────────────────────────────────────────────────────

async def test_a_mail_sent_at_once_carries_no_queue_moment(svc):
    await gwmail.Mailbox(svc).deliver([_note("DUMMY-now")])
    assert svc.sent == ["DUMMY-now"] and svc.queued == [None]


async def test_a_mail_sent_from_the_queue_carries_the_moment_it_was_queued(svc):
    box = gwmail.Mailbox(svc)
    svc.fail = 1
    await box.deliver([_note("DUMMY-later")])
    [row] = _rows(svc)
    await box.resend()
    assert svc.sent == ["DUMMY-later"] and svc.queued == [row["at"]], svc.queued


async def test_a_mail_lifted_after_a_restart_carries_the_moment_it_was_queued(svc):
    svc.egress = None
    await gwmail.Mailbox(svc).deliver([_note("DUMMY-update", kind="evt_update", variant="done")])
    [row] = _rows(svc)
    box = gwmail.Mailbox(svc)
    svc.egress = 3.0
    await box.resend()
    assert svc.queued == [row["at"]]
