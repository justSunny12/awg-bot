"""Приём события шлюза модулем подписчиков (`notify.eventq.adopt`, `forget`): договор модуля над очередью ядра.

Правила приёма (ключ повтора, пространство источника, годность записи, письма) проверяет ядро —
`tests5/service/kernel/test_events_adopt.py`; здесь — что договор их доводит: модули шлюза из сборки, слот в строке,
сводке и строке терминала, имя шлюза в строке терминала и письме (порт `Sources`, раз на слот за ответ; строка
снятого шлюза — без имени нынешнего владельца номера), потолок слота, побудка подписчика, отказ формы, операции только у сервера.

Цена ошибки: события двух шлюзов и сервера неотличимы в чате, в терминале и в письме; событие снятого шлюза
приписано шлюзу, получившему его номер; порт имени читается на каждую строку ответа; событие шлюза ждёт до срока опроса;
сборка не назвала модули шлюза — всё от шлюза показывается запасным шаблоном; шлюз сам себе принимает события.
"""
from __future__ import annotations

import json
import threading

import pytest

from awgbot.agent.kernel.events.adopt import HELD_MAX, HELD_SPAN
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.proto import events_load
from awgbot.proto.events_types import SAMPLES
from awgbot.proto.errors import ApiError
from awgbot.render.events import from_gateway

from . import _make
from .test_eventq_delivery import Watched

FOREIGN = ("gw.rekey",)
SWITCHED = "evt_gateway_link_keys_switched"     # модуль gw.rekey: несрочное, без полей и нити
UP = "evt_gateway_uplink_up"                     # модуль gw.mon — не назван сборкой
OWN = "evt_gateway_link_keys_failed"             # своё событие сервера
BROKEN = "evt_gateway_plumbing_broken"           # модуль gw.mon: поле-перечень `checks`
HOT = "evt_health_overheat"                      # модуль gw.mon: срочное, письмо через 15 минут без подтверждения


@pytest.fixture
def st(tmp_path):
    stand = _make.queue_stand(tmp_path, foreign=FOREIGN)
    admin = _make.participant(1, _make.ADAPTER, roles=("admin",))
    stand.people.add(admin, admin=True)
    yield stand
    stand.kernel.close()


def _adopt(st, slot: int, key: str, kind: str = SWITCHED, fields: object = None, **kw) -> str:
    return st.api.adopt(slot, key, kind, "", json.dumps(fields if fields is not None else {}), **kw)


def test_an_adopted_event_comes_to_the_subscriber_with_its_slot_and_an_own_one_without(st):
    assert _adopt(st, 3, "1:a") == "put"
    assert _adopt(st, 3, "1:a") == "known"
    st.emit(OWN)
    events = st.api.wait("telegram", timeout_s=0).events
    assert [(e.kind, e.slot, e.flaw) for e in events] == [(SWITCHED, 3, ""), (OWN, None, "")]


def test_an_adopted_event_ends_the_wait_of_the_subscriber(st):
    cond = Watched()
    st.queue._ring._cond = cond
    got: list[object] = []
    waiter = threading.Thread(target=lambda: got.append(st.api.wait("telegram", timeout_s=25)), daemon=True)
    waiter.start()
    assert cond.waiting.wait(timeout=10), "ожидание не началось"
    _adopt(st, 1, "a")
    waiter.join(timeout=5)
    assert got and [e.slot for e in got[0].events] == [1], "приём не разбудил ожидание подписчика"


def test_only_the_gateway_modules_named_by_the_assembly_may_send_their_records(st, tmp_path):
    _adopt(st, 1, "a", UP)
    _adopt(st, 1, "b")
    assert [(e.kind, e.flaw) for e in st.api.waiting("telegram")] == [(UP, "kind"), (SWITCHED, "")]
    (tmp_path / "bare").mkdir()
    bare = _make.queue_stand(tmp_path / "bare")
    bare.people.add(_make.participant(1, _make.ADAPTER, roles=("admin",)), admin=True)
    try:
        bare.api.adopt(1, "a", SWITCHED, "", "{}")
        assert [e.flaw for e in bare.api.waiting("telegram")] == ["kind"], "запись шлюза принята без модулей сборки"
    finally:
        bare.kernel.close()


def test_digests_after_a_pause_carry_their_source(st):
    for i in range(11):
        _adopt(st, 2, f"k{i}")
        st.emit(OWN)
    st.clock.shift(minutes=2)
    batch = st.api.wait("telegram", timeout_s=0)
    assert batch.events == ()
    assert sorted((d.slot or 0, len(d.seqs)) for d in batch.digests) == [(0, 11), (2, 11)]


def test_the_terminal_shows_the_slot_and_confirms_an_adopted_row(st):
    _adopt(st, 4, "a")
    st.emit(OWN)
    st.act_as(_make.CLI)
    assert [(e.kind, e.slot) for e in st.api.recent(10)] == [(SWITCHED, 4), (OWN, None)]
    items = st.api.pending().items
    assert [(e.kind, e.slot) for e in items] == [(SWITCHED, 4), (OWN, None)]
    assert st.api.ack("cli", [items[0].seq]) == 1, "терминал не подтвердил событие шлюза"
    assert [e.state for e in st.api.recent(10)] == ["acked", "new"]


def test_forget_withdraws_the_waiting_events_of_the_slot_only(st):
    _adopt(st, 1, "a")
    _adopt(st, 2, "a")
    st.emit(OWN)
    assert st.api.forget(1) == 1 and st.api.forget(1) == 0
    assert [e.slot for e in st.api.waiting("telegram")] == [2, None]


@pytest.mark.parametrize("args", [
    (0, "a", SWITCHED, "", "{}"),
    (1, "", SWITCHED, "", "{}"),
    (1, "a", "nosuch", "", "{}"),
    (1, "a", SWITCHED, "", "[]"),
    (1, "a", SWITCHED, "", "{"),
    (1, "a", SWITCHED, "", "[" * 64000),
    (1, "a", SWITCHED, "", '{"a":' + "[" * 63990),
    (True, "a", SWITCHED, "", "{}"),
])
def test_an_adopted_event_out_of_form_is_refused_and_lays_nothing(st, args):
    with pytest.raises(ApiError) as e:
        st.api.adopt(*args)
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "form")
    assert st.api.waiting("telegram") == []


@pytest.mark.parametrize("slot", [0, True])
def test_forget_refuses_a_slot_out_of_form(st, slot):
    _adopt(st, 1, "a")
    with pytest.raises(ApiError) as e:
        st.api.forget(slot)
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "form")
    assert len(st.api.waiting("telegram")) == 1


def test_deep_fields_within_the_length_lie_flawed_without_fields_and_the_batch_goes(st):
    nested = '{"n": ' + "[" * 500 + "]" * 500 + "}"
    assert st.api.adopt(1, "a", SWITCHED, "", nested) == "put"
    st.emit(OWN)
    events = st.api.wait("telegram", timeout_s=0).events
    assert [(e.flaw, e.fields) for e in events] == [("fields", "{}"), ("", "{}")]


@pytest.mark.parametrize("depth", [3, 500])
def test_a_deep_value_of_a_declared_list_field_lies_flawed_without_fields(tmp_path, depth):
    """Глубину объявленного поля проверяет схема записи, а не только разбор: перечень, чьи элементы — вложенные
    перечни, а не записи `gw_check`, в базу не ложится; тот же перечень из записей — ложится годным."""
    stand = _make.queue_stand(tmp_path, foreign=("gw.mon",))
    stand.people.add(_make.participant(1, _make.ADAPTER, roles=("admin",)), admin=True)
    try:
        nested = '{"checks": [' + "[" * depth + "]" * depth + "]}"
        assert stand.api.adopt(1, "a", BROKEN, "", nested) == "put"
        assert stand.api.adopt(1, "b", BROKEN, "", json.dumps({"checks": [SAMPLES["gw_check"]]})) == "put"
        got = [(e.flaw, e.fields) for e in stand.api.waiting("telegram")]
        assert got[0] == ("fields", "{}") and got[1][0] == "" and json.loads(got[1][1]) == {
            "checks": [SAMPLES["gw_check"]]}, got
    finally:
        stand.kernel.close()


def test_adopt_and_forget_are_declared_for_the_server_only():
    assert {"adopt", "forget"} <= eventq_api.SERVED["server"]
    assert not {"adopt", "forget"} & eventq_api.SERVED["gateway"], "приём событий шлюзов объявлен шлюзу"


# ── потолок и имя шлюза ──────────────────────────────────────────────────────

def test_a_slot_at_its_ceiling_is_answered_full_and_the_others_are_not(st):
    for i in range(HELD_MAX):
        assert _adopt(st, 1, f"k{i}") == "put"
    assert _adopt(st, 1, "over") == "full"
    assert _adopt(st, 1, "k0") == "known", "повтор принятого ключа при потолке — не «принято»"
    assert _adopt(st, 2, "over") == "put", "потолок одного шлюза задел другой"
    st.api.ack("telegram", [st.seqs()[0]])
    assert _adopt(st, 1, "over") == "full", "доставленная за час строка выпала из счёта"
    st.clock.shift(seconds=HELD_SPAN.total_seconds())
    assert _adopt(st, 1, "over") == "put", "ключ, отвеченный «полно», запомнен — повтор не ложится"


EARLY = "2000-01-01T00:00:00+00:00"              # слот заведён задолго до строк теста


class Names:
    """Порт имени шлюза (`needs.Sources`): имя, подпись и момент заведения по номеру слота; нет в словаре — слота
    нет. Чтения записываются."""

    def __init__(self, known: dict[int, tuple[str, str, str]]) -> None:
        self.known = known
        self.asked: list[int] = []

    def name(self, slot: int) -> tuple[str, str, str] | None:
        self.asked.append(slot)
        return self.known.get(slot)


def _named(tmp_path, sources, foreign=FOREIGN):
    stand = _make.queue_stand(tmp_path, foreign=foreign, sources=sources)
    stand.people.add(_make.participant(1, _make.ADAPTER, roles=("admin",)), admin=True)
    return stand


def test_the_terminal_line_of_a_gateway_event_names_the_gateway_and_an_own_one_does_not(tmp_path):
    stand = _named(tmp_path, Names({3: ("Pi", "dacha", EARLY), 5: ("Pi5", "", EARLY)}))
    try:
        _adopt(stand, 3, "a")
        _adopt(stand, 4, "a")
        _adopt(stand, 5, "a")
        stand.emit(SWITCHED)
        stand.act_as(_make.CLI)
        texts = [e.text for e in stand.api.recent(10)]
        own = texts[3]
        assert texts[:3] == [from_gateway(own, 3, "Pi", "dacha"), from_gateway(own, 4, gone=True),
                             from_gateway(own, 5, "Pi5")]
        assert [e.text for e in stand.api.pending().items] == texts
    finally:
        stand.kernel.close()


def test_a_row_taken_before_its_slot_was_made_is_of_the_former_gateway_and_bears_no_name(tmp_path):
    names = Names({})
    stand = _named(tmp_path, names)
    try:
        _adopt(stand, 2, "a")
        stand.emit(SWITCHED)
        stand.clock.shift(seconds=5)
        _adopt(stand, 2, "b")
        made = str(stand.clock.clock.moment())              # номер получил новый шлюз в миг второй строки
        names.known[2] = ("Pi", "", made)
        stand.act_as(_make.CLI)
        older, own, newer = (e.text for e in stand.api.recent(10))
        assert older == from_gateway(own, 2, gone=True), "строку прежнего шлюза назвали именем нынешнего"
        assert newer == from_gateway(own, 2, "Pi"), "строка, принятая в миг заведения слота, осталась без имени"
    finally:
        stand.kernel.close()


def test_the_name_port_is_read_once_per_slot_per_answer(tmp_path):
    names = Names({3: ("Pi", "", EARLY)})
    stand = _named(tmp_path, names)
    try:
        for k in "abc":
            _adopt(stand, 3, k)
        _adopt(stand, 4, "a")
        stand.act_as(_make.CLI)
        stand.api.recent(10)
        assert sorted(names.asked) == [3, 4], f"порт читается на каждую строку: {names.asked}"
        stand.api.pending()
        assert sorted(names.asked) == [3, 3, 4, 4], "второй ответ взял имена первого"
    finally:
        stand.kernel.close()


def test_without_the_port_or_when_it_fails_a_gateway_is_named_by_its_slot(tmp_path):
    class Broken:
        def name(self, slot: int) -> tuple[str, str, str] | None:
            raise RuntimeError("база занята")

    for i, sources in enumerate((None, Broken())):
        (tmp_path / str(i)).mkdir()
        stand = _named(tmp_path / str(i), sources)
        try:
            _adopt(stand, 2, "a")
            stand.emit(SWITCHED)
            stand.act_as(_make.CLI)
            gw, own = (e.text for e in stand.api.recent(10))
            assert gw == from_gateway(own, 2)
        finally:
            stand.kernel.close()


def test_a_letter_about_a_gateway_event_names_the_gateway(tmp_path):
    record = events_load.catalog()[HOT]
    stand = _named(tmp_path, Names({2: ("Pi", "", EARLY)}), foreign=("gw.mon",))
    try:
        _adopt(stand, 2, "a", HOT, record.sample(""))
        stand.emit(HOT, "", record.sample(""))
        stand.clock.shift(minutes=16)
        stand.escalate()
        gw, own = (text for text, _ in stand.letters.sent)
        assert gw == from_gateway(own, 2, "Pi")
    finally:
        stand.kernel.close()


def test_adopt_rejects_the_removed_mailed_argument(st):
    with pytest.raises(TypeError):
        _adopt(st, 1, "a", mailed=True)
    assert _adopt(st, 1, "a") == "put"
    assert st.api.waiting("telegram")[0].mailed is None
