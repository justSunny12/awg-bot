"""Интерфейс Telegram как подписчик очереди событий (`awgbot/bot/events/adapter.py`, `markup.py`):
адреса адресата по привязкам участника, текст шаблоном, звук по срочности, исход доставки очереди.

Очередь — настоящая (`agent/kernel/events`) над временной базой и каталогом поставки, бот —
подставной: копит отправки и отказывает по сценарию.

Цена ошибки: событие ушло не на те аккаунты или не ушло второму аккаунту администратора;
недоставленное подтверждено и потеряно; доставленное не подтверждено и приходит каждые
пятнадцать секунд; срочное пришло без звука в тихие часы.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramNetworkError

from awgbot.agent.kernel import tables
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events, To
from awgbot.bot import notifier
from awgbot.bot.events import adapter as ad
from awgbot.bot.events import markup
from awgbot.common import config
from awgbot.proto import events as ev
from awgbot.render import events as render

pytestmark = pytest.mark.unit

TZ = timezone(timedelta(hours=5))
ADMIN_A, ADMIN_B, USER, PEER = 7001, 7002, 7101, 7201


class Bot:
    """Подставной бот: `sent` — (адрес, текст, без звука, клавиатура); `fail` — адрес → исключение."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, str, bool, object]] = []
        self.fail: dict[int, Exception] = {}

    async def send_message(self, tg_id, text, reply_markup=None, disable_notification=False):
        if tg_id in self.fail:
            raise self.fail[tg_id]
        self.sent.append((int(tg_id), text, bool(disable_notification), reply_markup))
        return SimpleNamespace(message_id=len(self.sent))


def _who(pid: int, *accounts: int, extra=()) -> SimpleNamespace:
    bindings = [SimpleNamespace(provider="telegram", subject=str(a)) for a in accounts]
    bindings += [SimpleNamespace(provider=p, subject=s) for p, s in extra]
    return SimpleNamespace(id=pid, bindings=bindings)


class Identity:
    def __init__(self) -> None:
        self.people = {1: _who(1, ADMIN_A, ADMIN_B, extra=[("cli", "root")]), 5: _who(5, USER)}
        self.admin_pid: int | None = 1

    def admin(self):
        return None if self.admin_pid is None else self.people[self.admin_pid]

    def get(self, pid):
        return self.people[int(pid)]


class World:
    def __init__(self, path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_services(self.kernel.conn())
        self.events = Events(self.kernel, strict=True)
        self.identity = Identity()
        self.peer_targets = [PEER]
        self.services = SimpleNamespace(agent=SimpleNamespace(events=self.events, identity=self.identity),
                                        reserve_peer_admin_targets=lambda: list(self.peer_targets))
        self.bot = Bot()
        self.adapter = ad.Adapter(self.bot, self.services, tz=lambda: TZ)

    def state(self, seq: int) -> str:
        return str(self.kernel.conn().execute("SELECT state FROM ev_outbox WHERE seq = ?", (seq,)).fetchone()[0])

    def refused(self, reason: str = "DUMMY-reason") -> int:
        return self.events.emit(ev.evt_backup_refused, "", {"reason": reason})[0]


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setattr(notifier, "_silent_now", lambda force: False)
    monkeypatch.setattr(notifier, "_BATCH_PACING_SECONDS", 0)
    world = World(tmp_path / "k.db")
    yield world
    world.kernel.close()


async def _settled(w, seq: int, state: str) -> None:
    for _ in range(200):
        if w.state(seq) == state and seq not in w.adapter._inflight:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"событие {seq} в состоянии {w.state(seq)}, ждали {state}")


# ── адресаты ─────────────────────────────────────────────────────────────────

async def test_an_event_for_the_administrator_goes_to_every_telegram_account_of_his(w):
    seq = w.refused()
    assert await w.adapter.tick() == 1
    await _settled(w, seq, "acked")
    assert [s[0] for s in w.bot.sent] == [ADMIN_A, ADMIN_B]
    assert await w.adapter.tick() == 0 and len(w.bot.sent) == 2


async def test_before_the_administrator_is_a_participant_the_account_of_the_installation_is_used(w, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_ID", ADMIN_B)
    w.identity.admin_pid = None
    seq = w.refused()
    await w.adapter.tick()
    await _settled(w, seq, "acked")
    assert [s[0] for s in w.bot.sent] == [ADMIN_B]


async def test_an_event_for_a_participant_goes_to_his_accounts_and_for_the_peer_admin_to_those_who_opened(w):
    user = w.events.emit(ev.evt_device_handed_over, "", {"device": {"id": 4, "name": "DUMMY"},
                                                           "holder": {"id": 9, "name": "DUMMY"}}, to=[To("user", 5)])[0]
    peer = w.events.emit(ev.evt_reserveQuorum_code_wrong, "", {"left": 2}, to=[To("peer_admin")])[0]
    await w.adapter.tick()
    await _settled(w, user, "acked")
    await _settled(w, peer, "acked")
    assert sorted(s[0] for s in w.bot.sent) == [USER, PEER]


async def test_an_event_with_nobody_to_write_to_is_taken_off(w):
    w.peer_targets = []
    gone = w.events.emit(ev.evt_reserveQuorum_code_wrong, "", {"left": 2}, to=[To("peer_admin")])[0]
    lost = w.events.emit(ev.evt_device_handed_over, "", {"device": {"id": 4, "name": "DUMMY"},
                                                           "holder": {"id": 9, "name": "DUMMY"}}, to=[To("user", 404)])[0]
    await w.adapter.tick()
    assert (w.state(gone), w.state(lost)) == ("failed", "failed") and w.bot.sent == []


# ── текст и звук ─────────────────────────────────────────────────────────────

async def test_the_text_is_the_template_of_the_triple_and_the_fallback_without_one(w, monkeypatch):
    seq = w.refused("a<b")
    await w.adapter.tick()
    await _settled(w, seq, "acked")
    want = render.find(ev.evt_backup_refused, "", "admin").marked({"reason": "a<b"}, TZ)
    assert {s[1] for s in w.bot.sent} == {want}
    w.bot.sent.clear()
    monkeypatch.setattr(render, "find", lambda kind, variant, role: None)
    seq = w.refused()
    await w.adapter.tick()
    await _settled(w, seq, "acked")
    assert {s[1] for s in w.bot.sent} == {render.fallback(ev.evt_backup_refused)}


async def test_reference_marks_become_addresses_of_the_interface(w, monkeypatch):
    tpl = render.Template("evt_backup_refused", "", "admin", lambda s: "x " + render.ref("profile", 12, "DUMMY"))
    monkeypatch.setattr(render, "find", lambda kind, variant, role: tpl)
    w.adapter = ad.Adapter(w.bot, w.services, tz=lambda: TZ, href=lambda kind, ident: f"https://example.org/{kind}/{ident}")
    seq = w.refused()
    await w.adapter.tick()
    await _settled(w, seq, "acked")
    assert w.bot.sent[0][1] == 'x <a href="https://example.org/profile/12">DUMMY</a>'


async def test_the_sound_follows_the_urgency(w, monkeypatch):
    monkeypatch.setattr(notifier, "_silent_now", lambda force: True)          # тихие часы
    w.identity.people[1] = _who(1, ADMIN_A)
    loud = w.events.emit(ev.evt_interface_foreign_peer_found, "", {"address": "192.0.2.7"})[0]
    calm = w.refused()
    quiet = w.events.emit(ev.evt_softwareUpdate_prev_data_dropped, "", {"version": "5.0.0"})[0]
    await w.adapter.tick()
    for seq in (loud, calm, quiet):
        await _settled(w, seq, "acked")
    assert sorted(s[2] for s in w.bot.sent) == [False, True, True]
    by_text = {s[1]: s[2] for s in w.bot.sent}
    tpl = render.find(ev.evt_interface_foreign_peer_found, "", "admin")
    loud_text = (render.resolve_refs(tpl.marked({"address": "192.0.2.7"}, TZ), lambda kind, ident: None)
                 if tpl is not None else render.fallback(ev.evt_interface_foreign_peer_found))
    assert by_text[loud_text] is False


# ── исход доставки ───────────────────────────────────────────────────────────

async def test_a_network_failure_keeps_the_event_and_the_next_tick_sends_it_again(w):
    w.bot.fail = {ADMIN_A: TelegramNetworkError(method=None, message="DUMMY"),
                  ADMIN_B: TelegramNetworkError(method=None, message="DUMMY")}
    seq = w.refused()
    await w.adapter.tick()
    await _settled(w, seq, "new")
    assert w.bot.sent == []
    w.bot.fail = {}
    await w.adapter.tick()
    await _settled(w, seq, "acked")
    assert len(w.bot.sent) == 2


async def test_a_network_failure_of_an_event_with_mail_at_once_is_mailed_by_the_queue(w):
    letters = []
    w.events.mail_by(lambda event: letters.append(event.name) or True)
    w.identity.people[1] = _who(1, ADMIN_A)
    w.bot.fail = {ADMIN_A: TelegramNetworkError(method=None, message="DUMMY")}
    seq = w.events.emit(ev.evt_dns_resolver_down, "no_answer", {"addresses": ["192.0.2.1"]})[0]
    await w.adapter.tick()
    await _settled(w, seq, "new")
    await w.adapter.tick()
    await _settled(w, seq, "new")
    assert letters == ["evt_dns_resolver_down.no_answer"]


async def test_one_reached_account_is_a_delivery_and_none_reachable_is_a_failure(w):
    w.bot.fail = {ADMIN_A: RuntimeError("DUMMY-blocked")}
    one = w.refused()
    await w.adapter.tick()
    await _settled(w, one, "acked")
    w.bot.fail[ADMIN_B] = RuntimeError("DUMMY-blocked")
    none = w.refused("DUMMY-2")
    await w.adapter.tick()
    await _settled(w, none, "failed")
    assert await w.adapter.tick() == 0


async def test_an_ack_the_queue_refused_is_repeated_without_a_second_message(w):
    calls = []

    def told(event):
        calls.append(event.seq)
        if len(calls) == 1:
            raise RuntimeError("DUMMY")

    w.events.on_ack("updates.rolled_told", told)
    w.identity.people[1] = _who(1, ADMIN_A)
    seq = w.events.emit(ev.evt_softwareUpdate_rolled_back, "", {"version": "5.0.0", "prev": "4.2.0", "window": 600,
                                                                  "mark": "DUMMY"})[0]
    await w.adapter.tick()
    for _ in range(200):
        if seq in w.adapter._unacked:
            break
        await asyncio.sleep(0.01)
    assert w.state(seq) == "new" and len(w.bot.sent) == 1
    assert await w.adapter.tick() == 0
    assert w.state(seq) == "acked" and len(w.bot.sent) == 1 and calls == [seq, seq]


async def test_an_event_in_flight_is_not_taken_twice(w):
    seq = w.refused()
    w.adapter._inflight.add(seq)
    assert await w.adapter.tick() == 0 and w.bot.sent == []


# ── кнопки ───────────────────────────────────────────────────────────────────

def _data(keys) -> list[str]:
    return [b.callback_data for row in keys.inline_keyboard for b in row]


def test_a_known_action_becomes_a_button_over_hide_and_takes_its_reference_from_the_fields():
    from awgbot.bot.callbacks import HideCB, NoteCB
    keys = markup.of(("open:subscription", "do:extend"), {"profile": {"id": 12, "name": "DUMMY"}})
    assert _data(keys) == [NoteCB(kind="sub", ref=0).pack(), HideCB().pack()]
    keys = markup.of(("do:extend",), {"profile": {"id": 12, "name": "DUMMY"}})
    assert _data(keys) == [NoteCB(kind="extend", ref=12).pack(), HideCB().pack()]


def _labels(keys) -> list[str]:
    return [b.text for row in keys.inline_keyboard for b in row]


def test_a_ready_keyboard_takes_the_name_for_its_button_from_the_fields():
    """Клавиатура лидера при ничьей: кнопка переезда называет второй сервер по полю события; без поля
    и у кандидата — без имени. Берётся первая знакомая клавиатура из действий."""
    named = _labels(markup.of(("do:move", "open:reserve"), {"peer": "DUMMY-2"}))
    assert any("DUMMY-2" in label for label in named) and len(named) == 3
    assert not any("DUMMY-2" in label for label in _labels(markup.of(("do:move", "open:reserve"), {})))
    assert len(_labels(markup.of(("open:reserve",), {"peer": "DUMMY-2"}))) == 2


async def test_the_peer_admin_nobody_opened_the_bot_for_is_written_by_the_main_binding(w):
    """Этот бот не открывал ни один аккаунт администратора второго сервера: пишем основной привязке,
    как было до перечня открывших; пары нет (привязки нет) — некому."""
    w.peer_targets = []
    w.services.reserve_peer_admin_id = lambda: PEER
    seq = w.events.emit(ev.evt_reserveQuorum_code_wrong, "", {"left": 2}, to=[To("peer_admin")])[0]
    await w.adapter.tick()
    await _settled(w, seq, "acked")
    assert [s[0] for s in w.bot.sent] == [PEER]
    w.services.reserve_peer_admin_id = lambda: 0
    gone = w.events.emit(ev.evt_reserveQuorum_code_wrong, "", {"left": 1}, to=[To("peer_admin")])[0]
    await w.adapter.tick()
    assert w.state(gone) == "failed" and len(w.bot.sent) == 1


def test_an_unknown_action_leaves_only_hide():
    from awgbot.bot.callbacks import HideCB
    assert _data(markup.of(("do:something_new",), {})) == [HideCB().pack()]
    assert _data(markup.of((), {})) == [HideCB().pack()]


# ── повод по выпуску и письмо ────────────────────────────────────────────────

async def test_the_loop_delivers_an_event_right_after_its_commit(w, monkeypatch):
    monkeypatch.setattr(ad, "IDLE_S", 60.0)
    w.identity.people[1] = _who(1, ADMIN_A)
    w.events.on_emitted(w.adapter.wake)
    task = asyncio.get_running_loop().create_task(w.adapter.run())
    try:
        await asyncio.sleep(0.05)                                  # первый такт прошёл, цикл ждёт повода
        seq = await asyncio.to_thread(w.refused)
        await _settled(w, seq, "acked")
        assert [s[0] for s in w.bot.sent] == [ADMIN_A]
    finally:
        task.cancel()


def test_the_letter_is_the_plain_form_and_goes_only_when_mail_is_on():
    from awgbot.proto.eventq import Event
    from awgbot.runtime import eventmail

    sent: list[str] = []
    services = SimpleNamespace(on=True, email_alert_fallback_enabled=lambda: services.on,
                               email_send_alert=sent.append)
    send = eventmail.mailer(services, lambda: TZ)
    known = Event(seq=1, eid=1, at="DUMMY", kind=ev.evt_backup_refused, variant="", role="admin", pid=0,
                  urgency="normal", fields={"reason": "a<b"})
    flawed = Event(seq=2, eid=2, at="DUMMY", kind="evt_health_no_such_fact", variant="", role="admin", pid=0,
                   urgency="normal", fields={}, flaw="kind")
    assert send(known) is True and send(flawed) is True
    assert sent[0] == render.find(ev.evt_backup_refused, "", "admin").plain({"reason": "a<b"}, TZ) and "<" in sent[0]
    assert "<code>" not in sent[0] and "evt_health_no_such_fact" in sent[1] and "<code>" not in sent[1]
    services.on = False
    assert send(known) is False and len(sent) == 2


# ── сводка после простоя ─────────────────────────────────────────────────────

def _aged(w, minutes: int) -> None:
    """Все ждущие события — выпущены `minutes` минут назад (интерфейс молчал)."""
    from datetime import datetime
    clock = w.events._clock
    at = str(clock.moment(datetime.now(timezone.utc) - timedelta(minutes=minutes)))
    w.kernel.conn().execute("UPDATE ev_outbox SET at = ?", (at,))
    w.kernel.conn().commit()


async def test_after_idle_calm_events_come_as_one_silent_digest_and_all_are_acked(w):
    seqs = [w.refused(f"DUMMY-{i}") for i in range(11)]
    _aged(w, 10)
    assert await w.adapter.tick() == 1
    for seq in seqs:
        await _settled(w, seq, "acked")
    assert [s[0] for s in w.bot.sent] == [ADMIN_A, ADMIN_B], "сводка — одним сообщением на аккаунт"
    assert all(silent for _to, _text, silent, _keys in w.bot.sent)
    assert await w.adapter.tick() == 0 and len(w.bot.sent) == 2


async def test_many_events_at_once_without_idle_come_one_by_one(w):
    seqs = [w.refused(f"DUMMY-{i}") for i in range(11)]
    assert await w.adapter.tick() == 11
    for seq in seqs:
        await _settled(w, seq, "acked")
    assert len(w.bot.sent) == 22


async def test_a_digest_the_channel_did_not_take_waits_and_goes_again(w):
    seqs = [w.refused(f"DUMMY-{i}") for i in range(11)]
    _aged(w, 10)
    w.bot.fail = {ADMIN_A: TelegramNetworkError(method=None, message="DUMMY"),
                  ADMIN_B: TelegramNetworkError(method=None, message="DUMMY")}
    await w.adapter.tick()
    for seq in seqs:
        await _settled(w, seq, "new")
    w.bot.fail = {}
    assert await w.adapter.tick() == 1
    for seq in seqs:
        await _settled(w, seq, "acked")
    assert len(w.bot.sent) == 2
