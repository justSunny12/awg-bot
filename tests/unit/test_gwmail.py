"""Приёмник уведомлений шлюза без бота (runtime/gwmail.py) и общее правило письма
(common/alertmail.py).

Критичное администратору — письмом на ящик шлюза, когда ящик настроен и прямой
выход наружу есть (переключатель запасного канала бота здесь не действует);
остальное — строкой журнала: вид события и начало текста без разметки, не длиннее
200 знаков. Не ушедшее письмо ждёт в очереди и повторяется на такте монитора, не
теряясь при втором отказе; тот же текст в очередь второй раз не встаёт; очередь —
не больше 50, старое вытесняется строкой журнала. Ящик не настроен — строка
журнала, в очередь не кладётся. Подтверждение доставки — по факту письма или
журнала.

Цена ошибки: критичный алерт шлюза без бота, не дошедший никуда, — администратор
узнаёт о лежащем линке от пользователей; монитор, взводящий «показан» без
доставки, — тишина до следующей беды; пачка одинаковых писем после восстановления
выхода — шум.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.transit import Notification
from awgbot.common import alertmail, config
from awgbot.runtime import gwmail

pytestmark = pytest.mark.unit

ADMIN = 7


class _State:
    """Состояние шлюза: ключ → строка."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}

    def get_state(self, key: str) -> str | None:
        return self.kv.get(key)

    def set_state(self, key: str, value: str) -> bool:
        self.kv[key] = value
        return True


class _Svc:
    """Ящик и выход шлюза: что настроено, что отвечает, что ушло; состояние — для очереди."""

    def __init__(self) -> None:
        self.box = True
        self.egress: float | None = 12.5
        self.fail = 0                                        # столько следующих писем откажут
        self.sent: list[str] = []
        self.probes = 0
        self.db = _State()

    def email_configured(self) -> bool:
        return self.box

    def egress_probe(self) -> float | None:
        self.probes += 1
        return self.egress

    def email_send_alert(self, text: str, *, why: str = "", queued: str = "") -> None:
        if self.fail:
            self.fail -= 1
            raise OSError("DUMMY smtp refused")
        self.sent.append(text)


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN)


@pytest.fixture()
def svc():
    return _Svc()


def _note(text: str, *, critical: bool = True, tg_id: int = ADMIN, kind: str = "evt_gateway_link",
          variant: str = "down", confirmed: list | None = None) -> Notification:
    on_sent = (lambda: confirmed.append(text)) if confirmed is not None else None
    return Notification(tg_id, text, critical=critical, kind=kind, variant=variant, on_sent=on_sent)


def _lines(caplog, level: int) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "awgbot.gwmail" and r.levelno == level]


# ── правило ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("critical, tg_id, want", [(True, ADMIN, True), (True, 99, False), (False, ADMIN, False),
                                                   (False, 99, False)])
def test_only_a_critical_note_to_the_admin_goes_by_mail(critical, tg_id, want):
    assert alertmail.by_mail(critical, tg_id) is want


# ── доставка ─────────────────────────────────────────────────────────────────

async def test_a_critical_note_goes_by_mail_and_is_confirmed(svc):
    box, got = gwmail.Mailbox(svc), []
    await box.deliver([_note("DUMMY-alert", confirmed=got)])
    assert svc.sent == ["DUMMY-alert"] and got == ["DUMMY-alert"] and box.pending() == 0


async def test_an_ordinary_note_goes_to_the_journal_as_kind_and_plain_head(svc, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.gwmail")
    box, got = gwmail.Mailbox(svc), []
    text = "<b>DUMMY</b> &amp; " + "x" * 400
    await box.deliver([_note(text, critical=False, confirmed=got), _note("DUMMY-other", tg_id=99)])
    assert svc.sent == [] and svc.probes == 0, "рядовое уведомление ушло письмом или пробовало выход"
    lines = _lines(caplog, logging.INFO)
    first = next(ln for ln in lines if "evt_gateway_link.down" in ln and "DUMMY & x" in ln)
    head = first.split(": ", 1)[1]
    assert len(head) == gwmail.HEAD and "<b>" not in head, first
    assert any("DUMMY-other" in ln for ln in lines), "уведомление чужому адресату пропало, а не в журнал"
    assert got == [text], "запись в журнал — доставка у шлюза без бота"


async def test_without_a_way_out_the_mail_waits_and_goes_on_the_monitor_tick(svc):
    box, got = gwmail.Mailbox(svc), []
    svc.egress = None
    await box.deliver([_note("DUMMY-alert", confirmed=got)])
    assert svc.sent == [] and got == [] and box.pending() == 1, "не ушедшее письмо подтверждено или потеряно"
    await box.resend()
    assert svc.sent == [] and box.pending() == 1
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-alert"] and got == ["DUMMY-alert"] and box.pending() == 0


async def test_a_second_refusal_keeps_the_mail_and_the_third_try_sends_it(svc):
    box, got = gwmail.Mailbox(svc), []
    svc.fail = 2
    await box.deliver([_note("DUMMY-alert", confirmed=got)])
    await box.resend()
    assert svc.sent == [] and box.pending() == 1 and got == [], "второй отказ потерял письмо"
    await box.resend()
    assert svc.sent == ["DUMMY-alert"] and got == ["DUMMY-alert"] and box.pending() == 0


async def test_the_same_alert_rebuilt_every_tick_waits_once_and_is_confirmed_for_each(svc):
    box, got = gwmail.Mailbox(svc), []
    svc.egress = None
    for _ in range(3):
        await box.deliver([_note("DUMMY-alert", confirmed=got)])
    assert box.pending() == 1
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == ["DUMMY-alert"], "одно и то же письмо ушло несколько раз"
    assert got == ["DUMMY-alert"] * 3


async def test_without_a_mailbox_the_note_is_journaled_and_not_queued(svc, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")
    box, got = gwmail.Mailbox(svc), []
    svc.box = False
    await box.deliver([_note("DUMMY-alert" + "y" * 300, confirmed=got)])
    assert svc.sent == [] and svc.probes == 0 and box.pending() == 0 and got == []
    warned = _lines(caplog, logging.WARNING)
    assert len(warned) == 1 and len(warned[0]) < 300, warned


async def test_a_mailbox_removed_while_mail_waits_drops_the_queue_with_a_line_each(svc, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")
    box = gwmail.Mailbox(svc)
    svc.egress = None
    await box.deliver([_note("DUMMY-a"), _note("DUMMY-b")])
    caplog.clear()
    svc.box = False
    await box.resend()
    assert box.pending() == 0 and svc.sent == []
    warned = _lines(caplog, logging.WARNING)
    assert [any(t in ln for ln in warned) for t in ("DUMMY-a", "DUMMY-b")] == [True, True], warned


async def test_the_queue_keeps_the_newest_and_says_what_it_dropped(svc, caplog):
    caplog.set_level(logging.WARNING, logger="awgbot.gwmail")
    box = gwmail.Mailbox(svc)
    svc.egress = None
    await box.deliver([_note(f"DUMMY-{i:03d}") for i in range(gwmail.KEEP + 2)])
    assert box.pending() == gwmail.KEEP
    warned = _lines(caplog, logging.WARNING)
    assert any("DUMMY-000" in ln for ln in warned) and any("DUMMY-001" in ln for ln in warned), warned
    svc.egress = 3.0
    await box.resend()
    assert svc.sent == [f"DUMMY-{i:03d}" for i in range(2, gwmail.KEEP + 2)], "порядок или состав очереди"


async def test_a_plain_line_from_the_channel_is_journaled(svc, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.gwmail")
    await gwmail.Mailbox(svc).say("DUMMY <i>line</i>", silent=True)
    assert svc.sent == [] and any("DUMMY line" in ln for ln in _lines(caplog, logging.INFO))


async def test_a_failed_confirmation_does_not_stop_the_batch(svc, caplog):
    box = gwmail.Mailbox(svc)

    def boom():
        raise RuntimeError("DUMMY")
    await box.deliver([Notification(ADMIN, "DUMMY-1", critical=True, on_sent=boom), _note("DUMMY-2")])
    assert svc.sent == ["DUMMY-1", "DUMMY-2"]
