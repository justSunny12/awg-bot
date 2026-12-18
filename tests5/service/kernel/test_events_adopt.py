"""Приём события шлюза в очередь сервера (`kernel/events/adopt.py`, `Queue.adopt`): ключ повтора источника,
ключи в пространстве источника, годность записи, исходы и письма строки источника.

Цена ошибки: повтор слова шлюза — второе сообщение администратору; шлюз, чей администратор не читает сервер,
растит очередь сервера без конца, а шлюз с чужим кодом кладёт строки быстрее потолка короткими сроками или пока бот
их доставляет (или потолок одного шлюза глушит другие); кнопка под событием шлюза исполняется на сервере с полями
шлюза; событие шлюза вытесняет, гасит или закрывает
событие сервера или другого шлюза; доставка события шлюза исполняет действие, подписанное на сервере тем же
именем (тревога шлюза взводит отметку тревоги сервера); старое событие шлюза уходит письмом сразу после приёма,
вторым письмом после письма шлюза или убирается первой же уборкой вместе с ключом повтора; шлюз заставляет
сервер показать участника или устройство сервера по своему номеру; строка не по форме ломает выдачу пачки.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.kernel.events import Ack
from awgbot.agent.kernel.events import adopt as adopt_mod
from awgbot.agent.kernel.events import queue as queue_mod
from awgbot.agent.kernel.events.items import FLAW_FIELDS, FLAW_KIND, FLAW_TO, FLAW_VARIANT, KEY_MAX
from awgbot.proto import events_load
from tests5.kit import FakeClock, kernel_db

from . import _make

OWNERS = ("gw.mon", "health")             # модули источника; health — общий модуль обеих ролей

CATALOG = '''
[evt_dns_note]
owner = "agent.dns"
audience = ["admin"]
ttl = "none"

[evt_health_armed]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
after_ack = "health.armed"
after_fail = "health.lost"

[evt_health_down]
owner = "agent.health"
audience = ["admin"]
ttl = "none"
thread = "gwlink:{n}"
[evt_health_down.fields]
n = "int"

[evt_gateway_access]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
urgency = "critical"
ttl = "none"
mail_always = true

[evt_gateway_access_once]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
urgency = "critical"
ttl = "none"
dedup = "access"
mail_always = true
[evt_gateway_alarm]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
urgency = "critical"
ttl = "none"
thread = "gwlink:{n}"
dedup = "alarm:{n}"
escalate = "mail:15m"
mail_now = true
[evt_gateway_alarm.fields]
n = "int"

[evt_gateway_ask]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "2h"
actions = ["open:gateway", "do:retry", "do:skip"]

[evt_gateway_closed]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
live = "talk:{n}"
live_end = true
[evt_gateway_closed.fields]
n = "int"

[evt_gateway_device]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
[evt_gateway_device.fields]
device = "device"

[evt_gateway_devices]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
[evt_gateway_devices.fields]
devices = "list<device>"

[evt_gateway_down]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
thread = "gwlink:{n}"
[evt_gateway_down.fields]
n = "int"

[evt_gateway_joined]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
[evt_gateway_joined.fields]
who = "binding"

[evt_gateway_live]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
live = "talk:{n}"
[evt_gateway_live.fields]
n = "int"

[evt_gateway_long]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
thread = "gwlong:{s}"
live = "gwlong:{s}"
[evt_gateway_long.fields]
s = "str"

[evt_gateway_note]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
[evt_gateway_note.fields]
n = "int"

[evt_gateway_people]
owner = "agent.gw.mon"
side = "gateway"
audience = ["user"]
ttl = "none"

[evt_gateway_server]
owner = "agent.slots"
side = "server"
audience = ["admin"]
ttl = "none"

[evt_gateway_watch]
owner = "agent.health"
side = "server"
audience = ["admin"]
ttl = "none"

[evt_health_seen]
owner = "agent.health"
audience = ["admin"]
ttl = "none"

[evt_health_watched]
owner = "agent.health"
side = "server"
audience = ["admin"]
ttl = "none"

[evt_gateway_up]
owner = "agent.gw.mon"
side = "gateway"
audience = ["admin"]
ttl = "none"
thread = "gwlink:{n}"
clears = true
[evt_gateway_up.fields]
n = "int"

[evt_gateway_variants]
owner = "agent.gw.mon"
side = "gateway"
variants = ["a"]
audience = ["admin"]
ttl = "none"
'''

TG = "telegram"
HOUR = 3600
DAY = 24 * HOUR


class World:
    def __init__(self, tmp_path) -> None:
        self.kernel = kernel_db(tmp_path / "a.db")
        self.clock = FakeClock()
        # строгий режим: приём строгим не бывает — изъян источника и здесь ложится строкой
        self.q = _make.queue(self.kernel, self.clock.clock, strict=True, catalog=events_load.parse_all(CATALOG))
        self.letters: list[str] = []
        self._ok = True

    def take(self, src: int, key: str, kind: str, fields: dict | None = None, variant: str = "", **kw) -> str:
        return self.q.adopt(src, key, kind, variant, fields, owners=OWNERS, **kw)

    def rows(self):
        return list(self.q.recent(500))

    def last(self):
        return self.rows()[-1]

    def state(self, seq: int) -> str:
        return {r.seq: r.state for r in self.rows()}[seq]

    def moment(self, delta: timedelta = timedelta(0)) -> str:
        return str(self.clock.clock.moment(self.clock.now() + delta))

    def mail(self, ok: bool = True) -> None:
        self.q.mail_by(self)
        self._ok = ok

    def alert(self, text: str, queued_at: str) -> bool:
        self.letters.append(queued_at)
        return self._ok


@pytest.fixture
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.kernel.close()


# ── ключ повтора и моменты ───────────────────────────────────────────────────

def test_a_repeated_key_of_a_source_is_known_and_the_same_key_of_another_source_is_not(w):
    assert w.take(1, "7:a", "evt_gateway_note", {"n": 1}) == "put"
    assert w.take(1, "7:a", "evt_gateway_note", {"n": 1}) == "known"
    assert len(w.rows()) == 1, "повтор слова лёг второй строкой"
    assert w.take(2, "7:a", "evt_gateway_note", {"n": 1}) == "put", "ключ другого шлюза принят за повтор"
    assert [r.src for r in w.rows()] == [1, 2]
    w.q.settle(TG, [w.rows()[0].seq], "delivered")
    assert w.take(1, "7:a", "evt_gateway_note", {"n": 1}) == "known", "ключ доставленной строки забыт"


def _fill(w, n: int, **kw) -> None:
    for i in range(n):
        assert w.take(1, f"k{i}", "evt_gateway_note", {"n": i}, **kw) == "put"


def test_a_source_at_its_ceiling_lays_no_more_and_its_key_is_not_kept(w):
    _fill(w, adopt_mod.HELD_MAX)
    assert w.take(1, "over", "evt_gateway_note", {"n": -1}) == "full"
    assert len(w.rows()) == adopt_mod.HELD_MAX, "строка сверх потолка легла"
    assert w.take(1, "k0", "evt_gateway_note", {"n": 0}) == "known"
    assert w.take(2, "over", "evt_gateway_note", {"n": -1}) == "put", "потолок одного источника задел другой"
    w.clock.shift(seconds=adopt_mod.HELD_SPAN.total_seconds())
    w.q.settle(TG, [w.rows()[0].seq], "delivered")
    assert w.take(1, "over", "evt_gateway_note", {"n": -1}) == "put", "ключ отвеченного «полно» запомнен"


def test_rows_of_a_short_term_laid_one_after_another_reach_the_ceiling(w):
    for i in range(adopt_mod.HELD_MAX):
        assert w.take(1, f"k{i}", "evt_gateway_note", {"n": i}, left=1) == "put"
        w.clock.shift(seconds=2)
    assert w.take(1, "over", "evt_gateway_note", {"n": -1}, left=1) == "full", \
        "строки, чей срок вышел за час приёма, выпали из счёта"


def test_rows_delivered_within_the_span_stay_on_the_account_until_the_span_is_over(w):
    _fill(w, adopt_mod.HELD_MAX)
    w.q.settle(TG, [r.seq for r in w.rows()], "delivered")
    assert w.take(1, "over", "evt_gateway_note", {"n": -1}) == "full", "доставленные за час строки выпали из счёта"
    w.clock.shift(seconds=adopt_mod.HELD_SPAN.total_seconds() - 1)
    assert w.take(1, "over", "evt_gateway_note", {"n": -1}) == "full"
    w.clock.shift(seconds=1)
    assert w.take(1, "over", "evt_gateway_note", {"n": -1}) == "put", \
        "принятые раньше окна и уже не ждущие строки держат потолок"


def test_a_waiting_row_older_than_the_span_stays_on_the_account(w):
    _fill(w, adopt_mod.HELD_MAX)
    w.clock.shift(seconds=2 * adopt_mod.HELD_SPAN.total_seconds())
    assert w.take(1, "over", "evt_gateway_note", {"n": -1}) == "full", "ждущая строка старше окна выпала из счёта"


def test_the_moments_of_a_source_row_go_by_its_age_and_term_from_the_receipt(w):
    w.take(1, "a", "evt_gateway_ask", age=3 * HOUR, left=600)
    row = w.last()
    assert (row.got, row.at, row.until) == (w.moment(), w.moment(-timedelta(hours=3)), w.moment(timedelta(minutes=10)))
    w.take(1, "b", "evt_gateway_ask")
    row = w.last()
    assert (row.at, row.until) == (row.got, ""), "строка без названного остатка срока получила срок"


def test_the_age_and_the_term_named_by_a_source_are_held_in_their_bounds(w):
    w.take(1, "a", "evt_gateway_ask", age=-50, left=0)
    row = w.last()
    assert (row.at, row.until) == (w.moment(), w.moment(timedelta(seconds=1)))
    w.take(1, "b", "evt_gateway_ask", age=10 ** 10, left=10 ** 10)
    row = w.last()
    assert (row.at, row.until) == (w.moment(-adopt_mod.AGE_MAX), w.moment(adopt_mod.AGE_MAX))
    w.take(1, "c", "evt_gateway_ask", age=10 ** 20, left=10 ** 20)
    row = w.last()
    assert (row.at, row.until) == (w.moment(-adopt_mod.AGE_MAX), w.moment(adopt_mod.AGE_MAX)), \
        "число за пределом промежутка уронило приём"


def test_a_flawed_row_of_a_source_carries_its_key_too(w):
    assert w.take(1, "x", "evt_gateway_nosuch") == "put"
    assert w.take(1, "x", "evt_gateway_nosuch") == "known", "повтор слова с изъяном лёг второй строкой"
    row, = w.rows()
    assert (row.flaw, row.src) == (FLAW_KIND, 1)


def test_the_purge_counts_a_source_row_from_its_receipt(w):
    w.take(1, "old", "evt_gateway_note", {"n": 1}, age=20 * DAY)
    seq = w.last().seq
    w.q.settle(TG, [seq], "delivered")
    w.q.purge()
    assert [r.seq for r in w.rows()] == [seq], "только что принятое старое событие убрано первой уборкой"
    w.clock.shift(days=queue_mod.KEEP_DAYS + 1)
    w.q.purge()
    assert w.rows() == [], "строка источника пережила срок хранения от приёма"


# ── пространство источника ───────────────────────────────────────────────────

def test_a_thread_of_one_source_replaces_neither_another_source_nor_the_server(w):
    own, = w.q.emitter.emit("evt_health_down", "", {"n": 1})
    w.take(2, "a", "evt_gateway_down", {"n": 1})
    two = w.last().seq
    w.take(1, "b", "evt_gateway_down", {"n": 1})
    first = w.last().seq
    w.take(1, "c", "evt_gateway_down", {"n": 1})
    states = {s: w.state(s) for s in (own, two, first)}
    assert states == {own: "new", two: "new", first: "replaced"}, "нить источника — не своя"
    w.q.emitter.emit("evt_health_down", "", {"n": 1})
    assert [w.state(s) for s in (own, two, w.rows()[3].seq)] == ["replaced", "new", "new"], \
        "событие сервера вытеснило событие шлюза"


def test_the_all_clear_of_one_source_withdraws_only_its_own_thread(w):
    own, = w.q.emitter.emit("evt_health_down", "", {"n": 1})
    w.take(2, "a", "evt_gateway_down", {"n": 1})
    two = w.last().seq
    w.take(1, "b", "evt_gateway_down", {"n": 1})
    first = w.last().seq
    w.take(1, "u", "evt_gateway_up", {"n": 1})
    assert [w.state(s) for s in (own, two, first, w.last().seq)] == ["new", "new", "replaced", "new"]


def test_once_counts_in_the_space_of_its_source(w):
    assert w.take(1, "a", "evt_gateway_alarm", {"n": 1}) == "put"
    assert w.take(2, "b", "evt_gateway_alarm", {"n": 1}) == "put", "тревога шлюза погасила тревогу другого"
    assert w.q.emitter.emit("evt_gateway_alarm", "", {"n": 1}) != (), "тревога шлюза погасила тревогу сервера"
    assert w.take(1, "c", "evt_gateway_alarm", {"n": 1}) == "same"
    assert w.take(1, "c", "evt_gateway_alarm", {"n": 1}) == "same", "ключ слова, которое не легло, запомнен"
    assert len(w.rows()) == 3
    w.q.settle(TG, [w.rows()[0].seq], "delivered")
    assert w.take(1, "c", "evt_gateway_alarm", {"n": 1}) == "put"


def test_once_of_this_installation_does_not_hold_back_a_source_and_holds_its_own(w):
    assert w.q.emitter.emit("evt_gateway_alarm", "", {"n": 1}) != ()
    assert w.take(1, "a", "evt_gateway_alarm", {"n": 1}) == "put", "тревога сервера погасила тревогу шлюза"
    assert w.q.emitter.emit("evt_gateway_alarm", "", {"n": 1}) == (), "своя тревога не погашена своей ждущей"
    assert [r.src for r in w.rows()] == [0, 1]


def test_keys_of_a_source_start_with_its_prefix_and_long_ones_are_folded_whole(w):
    w.take(1, "s", "evt_gateway_down", {"n": 1})
    assert w.last().thread == "gw1:gwlink:1"
    long = "x" * 300
    w.take(1, "a", "evt_gateway_long", {"s": long})
    w.take(1, "b", "evt_gateway_long", {"s": long + "y"})
    a, b = w.rows()[-2:]
    for row in (a, b):
        assert row.thread.startswith("gw1:") and row.live.startswith("gw1:")
        assert len(row.thread) <= KEY_MAX and len(row.live) <= KEY_MAX, "ключ источника длиннее предела"
    assert a.thread != b.thread and a.live != b.live, "два длинных ключа склеились"
    assert w.state(a.seq) == "new", "событие с другим длинным ключом вытеснило первое"


def test_an_open_live_message_of_one_source_is_not_closed_by_another(w):
    w.take(1, "a", "evt_gateway_live", {"n": 1})
    open_one = w.last().seq
    w.take(2, "b", "evt_gateway_closed", {"n": 1})
    w.q.settle(TG, [r.seq for r in w.rows()], "delivered")
    w.clock.shift(days=queue_mod.KEEP_DAYS + 1)
    w.q.purge()
    assert [r.seq for r in w.rows()] == [open_one], "закрытие другого шлюза закрыло открытое сообщение"


# ── что сервер принимает ─────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, variant, fields, flaw", [
    ("evt_gateway_nosuch", "", {}, FLAW_KIND),
    ("evt_gateway_variants", "b", {}, FLAW_VARIANT),
    ("evt_gateway_variants", "", {}, FLAW_VARIANT),
    ("evt_dns_note", "", {}, FLAW_KIND),                                    # владелец не из модулей источника
    ("evt_gateway_server", "", {}, FLAW_KIND),                              # запись стороны сервера
    ("evt_gateway_watch", "", {}, FLAW_KIND),                               # она же у общего модуля
    ("evt_health_watched", "", {}, FLAW_KIND),                              # общий модуль, выпускает только сервер
    ("evt_gateway_device", "", {"device": {"id": 1, "name": "x"}}, FLAW_KIND),
    ("evt_gateway_devices", "", {"devices": [{"id": 1, "name": "x"}]}, FLAW_KIND),
    ("evt_gateway_people", "", {}, FLAW_TO),
    ("evt_gateway_note", "", {"n": 1, "m": 2}, FLAW_FIELDS),
    ("evt_gateway_down", "", {}, FLAW_FIELDS),
])
def test_a_record_the_source_may_not_send_lies_flawed_with_its_source(w, kind, variant, fields, flaw):
    assert w.take(3, "k", kind, fields, variant) == "put"
    row, = w.rows()
    assert (row.flaw, row.src, row.to.role, row.urgency) == (flaw, 3, "admin", "normal")
    assert (row.fields, row.thread, row.live, row.actions) == ({}, "", "", ())


def test_a_record_with_a_reference_inside_a_composite_field_lies_flawed(w, monkeypatch):
    monkeypatch.setitem(adopt_mod.RECORDS, "binding", {**adopt_mod.RECORDS["binding"], "who": "participant?"})
    assert w.take(1, "k", "evt_gateway_joined", {"who": {"provider": "telegram", "subject": "1", "name": "x"}}) == "put"
    assert w.last().flaw == FLAW_KIND


def test_a_record_of_a_source_module_lies_as_it_is(w):
    w.take(1, "k", "evt_gateway_note", {"n": 1})
    row = w.last()
    assert (row.flaw, row.fields, row.src, row.kind) == ("", {"n": 1}, 1, "evt_gateway_note")
    w.take(1, "j", "evt_gateway_joined", {"who": {"provider": "telegram", "subject": "1", "name": "x"}})
    assert w.last().flaw == "", "составное поле без ссылки принято за ссылку"
    w.take(1, "s", "evt_health_seen")
    assert w.last().flaw == "", "запись общего модуля без стороны принята за запись сервера"


@pytest.mark.parametrize("src, key, kind, variant", [
    (0, "k", "evt_gateway_note", ""),
    (65, "k", "evt_gateway_note", ""),
    (True, "k", "evt_gateway_note", ""),
    (1, "", "evt_gateway_note", ""),
    (1, "k" * 65, "evt_gateway_note", ""),
    (1, "k", "evt_Gateway_note", ""),
    (1, "k", "evt_gateway_" + "x" * 40, ""),
    (1, "k", "evt_gateway_variants", "A"),
])
def test_arguments_out_of_form_are_refused_to_the_caller_and_lay_nothing(w, src, key, kind, variant):
    with pytest.raises(ValueError):
        w.q.adopt(src, key, kind, variant, {}, owners=OWNERS)
    assert w.rows() == []


# ── исходы и письма ──────────────────────────────────────────────────────────

def test_no_owner_action_runs_for_a_source_row_neither_at_its_outcome_nor_as_a_debt(w):
    ran: list[tuple[str, int]] = []
    w.q.on_ack("health.armed", Ack(lambda row: ran.append(("ack", row.seq))))
    w.q.on_ack("health.lost", Ack(lambda row: ran.append(("fail", row.seq))))
    w.take(1, "a", "evt_health_armed")
    w.take(1, "b", "evt_health_armed")
    a, b = (r.seq for r in w.rows())
    assert w.q.settle(TG, [a], "delivered") == 1 and w.q.settle(TG, [b], "failed_other") == 1
    w.clock.shift(hours=1)
    w.q.escalate()
    assert ran == [], "действие, подписанное на сервере, исполнено по событию шлюза"
    own, = w.q.emitter.emit("evt_health_armed")
    w.q.settle(TG, [own], "delivered")
    assert ran == [("ack", own)], "своя строка действие владельца не исполнила"


def test_an_eager_action_does_not_run_when_a_source_row_is_laid(w):
    ran: list[int] = []
    w.q.on_ack("health.armed", Ack(lambda row: ran.append(row.seq), eager=True))
    w.q.own_channel_by(lambda: False)
    w.take(1, "a", "evt_health_armed")
    assert ran == []


def test_the_term_of_a_letter_of_a_source_row_runs_from_its_receipt(w):
    w.mail()
    w.take(1, "a", "evt_gateway_alarm", {"n": 1}, age=3 * HOUR)
    at = w.last().at
    assert w.q.escalate() == 0 and w.letters == [], "старое событие шлюза ушло письмом сразу после приёма"
    w.clock.shift(minutes=15)
    assert w.q.escalate() == 1
    assert w.letters == [at], "письмо по сроку не несёт момента события"


def test_a_source_row_not_mailed_yet_goes_by_mail_when_the_channel_fails(w):
    w.mail()
    w.take(1, "a", "evt_gateway_alarm", {"n": 1})
    w.q.settle(TG, [w.last().seq], "failed_network")
    assert w.letters == [""], "письмо «сразу» по событию шлюза не ушло"


def test_the_server_writes_the_letter_always_for_a_source_row_after_the_commit(w):
    # у шлюза почты нет: письмо «всегда» по его строке пишет сервер, как по своей
    w.mail()
    with w.kernel.tx(owner="slots"):
        assert w.take(1, "a", "evt_gateway_access") == "put"
        assert w.letters == [], "письмо до коммита приёма"
    assert w.letters == [""], "письмо «всегда» по строке шлюза не ушло"
    assert w.take(1, "a", "evt_gateway_access") == "known"
    assert w.letters == [""], "повтор слова шлюза — второе письмо"


def test_the_same_event_still_waiting_writes_no_second_letter_always(w):
    w.mail()
    assert w.take(1, "a", "evt_gateway_access_once") == "put"
    assert w.take(1, "b", "evt_gateway_access_once") == "same"
    assert w.letters == [""], "такое же ждущее событие шлюза — второе письмо «всегда»"


def test_a_rolled_back_receipt_writes_no_letter_always(w):
    w.mail()
    with pytest.raises(RuntimeError):
        with w.kernel.tx(owner="slots"):
            w.take(1, "a", "evt_gateway_access")
            raise RuntimeError("DUMMY")
    assert w.letters == [], "письмо по откатившемуся приёму"


def test_a_source_row_of_a_record_without_the_letter_always_is_not_mailed_at_receipt(w):
    w.mail()
    w.take(1, "a", "evt_gateway_alarm", {"n": 1})
    w.take(1, "b", "evt_gateway_none_such")
    assert w.letters == [], "письмо при приёме строки без «всегда» или с изъяном"


def test_a_source_only_lowers_the_urgency_and_its_row_has_no_buttons_whatever_the_catalog_says(w):
    w.take(1, "a", "evt_gateway_alarm", {"n": 1}, quiet=True)
    assert w.last().urgency == "silent"
    w.take(1, "b", "evt_gateway_alarm", {"n": 2})
    assert w.last().urgency == "critical"
    w.take(1, "c", "evt_gateway_ask")
    assert w.last().actions == (), "кнопка каталога под событием шлюза исполнилась бы на сервере"
    w.q.emitter.emit("evt_gateway_ask")
    assert w.last().actions == ("open:gateway", "do:retry", "do:skip"), "своё событие лишилось кнопок"


def test_a_laid_row_wakes_the_subscriber_after_the_commit_and_a_rolled_back_one_does_not(w):
    since = w.q.mark()
    with pytest.raises(RuntimeError):
        with w.kernel.tx(owner="slots"):
            assert w.take(1, "a", "evt_gateway_note", {"n": 1}) == "put"
            assert w.q.wait(0, since=since) is False, "повод до коммита"
            raise RuntimeError("DUMMY")
    assert w.rows() == [] and w.q.wait(0, since=since) is False, "откат разбудил подписчика"
    assert w.take(1, "a", "evt_gateway_note", {"n": 1}) == "put", "ключ строки откатившейся транзакции запомнен"
    assert w.q.wait(0, since=since) is True
    since = w.q.mark()
    assert w.take(1, "a", "evt_gateway_note", {"n": 1}) == "known"
    assert w.q.wait(0, since=since) is False, "повтор слова разбудил подписчика"


# ── сводка по паре «адресат, источник» ───────────────────────────────────────

def _notes(w, src: int, count: int, start: int = 0, **kw) -> list[int]:
    for i in range(start, start + count):
        w.take(src, f"n{i}", "evt_gateway_note", {"n": i}, **kw)
    return [r.seq for r in w.rows() if r.src == src][-count:]


def test_calm_rows_of_a_source_and_of_this_installation_fold_into_separate_digests(w):
    mine = [w.q.emitter.emit("evt_dns_note")[0] for _ in range(11)]
    theirs = _notes(w, 1, 11)
    w.clock.shift(minutes=2)
    rows, digests = w.q.waiting(TG)
    assert rows == ()
    assert sorted((d.src, d.seqs) for d in digests) == [(0, tuple(mine)), (1, tuple(theirs))], \
        "события шлюза и сервера сведены вместе"


def test_the_threshold_of_a_digest_is_counted_per_source(w):
    _notes(w, 1, 6)
    _notes(w, 2, 6)
    for _ in range(6):
        w.q.emitter.emit("evt_dns_note")
    w.clock.shift(minutes=2)
    rows, digests = w.q.waiting(TG)
    assert digests == () and len(rows) == 18, "порог сводки считан по адресату, а не по паре с источником"


def test_the_oldest_row_of_a_digest_is_by_its_moment_not_by_its_number(w):
    first, = _notes(w, 1, 1)
    second, = _notes(w, 1, 1, start=1, age=2 * HOUR)
    rows, digests = w.q.waiting(TG)
    assert rows == () and [(d.src, d.seqs) for d in digests] == [(1, (first, second))], \
        "старшая строка сводки взята по номеру"


def test_urgent_and_flawed_source_rows_stay_out_of_a_digest_and_new_rows_have_no_mail_mark(w):
    calm = _notes(w, 1, 11)
    w.take(1, "alarm", "evt_gateway_alarm", {"n": 1})
    w.take(1, "flaw", "evt_gateway_nosuch")
    _notes(w, 2, 2, start=50)
    w.clock.shift(minutes=2)
    rows, digests = w.q.waiting(TG)
    assert [r.kind for r in rows] == ["evt_gateway_alarm", "evt_gateway_nosuch", "evt_gateway_note",
                                      "evt_gateway_note"]
    d, = digests
    assert (d.src, d.seqs, d.mailed) == (1, tuple(calm), 0), "письма сводки считаны не по её источнику"


# ── forget ───────────────────────────────────────────────────────────────────

def test_forget_withdraws_only_the_waiting_rows_of_the_named_source(w):
    a, b = _notes(w, 1, 2)
    other, = _notes(w, 2, 1, start=10)
    mine, = w.q.emitter.emit("evt_dns_note")
    w.q.settle(TG, [a], "delivered")
    assert w.q.forget(1) == 1
    assert {s: w.state(s) for s in (a, b, other, mine)} == {a: "acked", b: "replaced", other: "new", mine: "new"}
    assert w.q.forget(1) == 0
    assert w.q.settle(TG, [b], "delivered") == 0, "исход по снятой строке принят"
    assert w.take(1, "n1", "evt_gateway_note", {"n": 1}) == "known", "ключ повтора снятой строки забыт"


@pytest.mark.parametrize("src", [0, -1, 65, True])
def test_forget_refuses_a_source_out_of_form_and_withdraws_nothing(w, src):
    seq, = _notes(w, 1, 1)
    mine, = w.q.emitter.emit("evt_dns_note")
    with pytest.raises(ValueError):
        w.q.forget(src)
    assert (w.state(seq), w.state(mine)) == ("new", "new")


def test_forget_writes_in_the_transaction_of_its_caller(w):
    seq, = _notes(w, 1, 1)
    with pytest.raises(RuntimeError):
        with w.kernel.tx(owner="slots"):
            assert w.q.forget(1) == 1
            raise RuntimeError("DUMMY")
    assert w.state(seq) == "new", "снятие осталось после отката транзакции вызывающего"


def test_adopt_rejects_the_removed_mailed_argument(w):
    with pytest.raises(TypeError):
        w.take(1, "a", "evt_gateway_alarm", {"n": 1}, mailed=True)
    assert w.take(1, "a", "evt_gateway_alarm", {"n": 1}) == "put"
    assert w.last().mailed == ""
