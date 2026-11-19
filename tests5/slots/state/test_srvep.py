"""Адрес, по которому шлюз доказанно достучался до сервера (`slots.md` I.5 `srv_ep`, II.5.2 `Sections`, II.9
`slots.deliver`; правила 32, 33): снимок с адресом, отличным от собственного, — подстановка в `Endpoint` раздела
`link` документа ЭТОГО слота и `Channel.srv_ep` (из него резерв берёт хост зонда); равен собственному — снята;
снимок без поля не трогает; правка собственного адреса снимает подстановки, доказанные при прежнем, тактом
`slots.deliver`, разбуженным коммитом `configs`.

Цена ошибки: шлюз за NAT площадки получает в документе адрес, по которому до сервера не достучаться, и
пропадает; подстановка переживает смену адреса сервера и уводит шлюз на прежний; мусор вместо адреса попадает в
конфиг линка.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import wgconf

from .._make import SERVER_HOST, link_of
from ..cfg._make import Sess, doc_of, first_doc, settled

PROVED = "198.51.100.20"


def _settled(w):
    w.usable_slot(1)
    s = Sess(w, 1)
    d = first_doc(s)
    settled(s, d)
    return s, d


def _endpoint(d):
    assert d.link is not None
    return wgconf.parse(d.link.conf).get("Peer", "Endpoint")


def test_a_proved_address_other_than_the_own_one_is_taken(w):
    s, _ = _settled(w)
    s.delta(srv_ep=PROVED)
    s.settle()
    assert w.slots.channel(1).srv_ep == PROVED


def test_the_document_of_this_slot_carries_the_proved_address(w):
    """Правило 32: документ ЭТОГО слота несёт доказанный адрес в `Endpoint`, порт — прежний порт линка."""
    s, _ = _settled(w)
    start = len(s.got)
    s.delta(srv_ep=PROVED)
    got = [m for m in s.got[start:] + s.settle() if m.kind == "cfg"]
    assert got, "подстановка адреса не вызвала документ"
    assert _endpoint(doc_of(got[-1])) == f"{PROVED}:{link_of(1)[1]}"


def test_another_slot_keeps_the_own_address(w):
    s, _ = _settled(w)
    s.delta(srv_ep=PROVED)
    s.settle()
    w.usable_slot(2)
    d2 = first_doc(Sess(w, 2))
    assert _endpoint(d2) == f"{SERVER_HOST}:{link_of(2)[1]}", "подстановка одного шлюза ушла другому"


def test_the_own_address_in_the_snapshot_drops_the_substitution(w):
    s, _ = _settled(w)
    s.delta(srv_ep=PROVED)
    s.delta(srv_ep=SERVER_HOST)
    s.settle()
    assert w.slots.channel(1).srv_ep is None


def test_a_snapshot_without_the_field_leaves_the_substitution(w):
    """«Не знаю» — не «нет»: снимок без поля (рукопожатие не свежее) подстановку не снимает."""
    s, _ = _settled(w)
    s.delta(srv_ep=PROVED)
    s.delta(egress_ok=True)
    s.snap(egress_ok=True)
    s.settle()
    assert w.slots.channel(1).srv_ep == PROVED


def test_a_non_unicast_address_is_dropped_as_if_absent(w):
    s, _ = _settled(w)
    s.delta(srv_ep="127.0.0.1")
    s.delta(srv_ep="0.0.0.0")
    s.delta(srv_ep="198.51.100.20:443")
    s.settle()
    assert w.slots.channel(1).srv_ep is None, "в конфиг линка шёл бы адрес, по которому не стучатся"


def test_a_change_of_the_own_address_drops_the_substitutions_at_once(w):
    """Правило 33: правка собственного адреса будит `slots.deliver` коммитом `configs` (до следующего периода
    монитора) — подстановки, доказанные при прежнем адресе, сняты, документ уходит сразу."""
    s, _ = _settled(w)
    s.delta(srv_ep=PROVED)
    s.settle()
    w.low.own_host = "203.0.113.77"
    w.sched("slots").committed(_commit_of("configs"))
    assert "slots.deliver" in w.sched("slots").woken(), "правка адреса не будит доставку"
    start = len(s.got)
    w.sched("slots").run_woken()
    assert w.slots.channel(1).srv_ep is None, "подстановка пережила смену собственного адреса"
    got = [m for m in s.got[start:] + s.settle() if m.kind == "cfg"]
    assert got and _endpoint(doc_of(got[-1])) == f"203.0.113.77:{link_of(1)[1]}"


def test_an_unchanged_own_address_does_not_drop_anything(w):
    s, _ = _settled(w)
    s.delta(srv_ep=PROVED)
    s.settle()
    w.tick("slots.deliver")
    assert w.slots.channel(1).srv_ep == PROVED


# ── собственный адрес именем ─────────────────────────────────────────────────
# имя разрешает порт сети сборки (`names`: стенд — `w.dns`); настоящих запросов DNS нет

OWN_NAME = "vpn.example.org"
OWN_IP = "203.0.113.5"


def _named(w):
    w.low.own_host = OWN_NAME
    w.dns.answers[OWN_NAME] = [OWN_IP]
    return _settled(w)


def test_an_own_name_is_resolved_and_a_proved_address_other_than_it_is_taken(w):
    s, _ = _named(w)
    s.delta(srv_ep=PROVED)
    s.settle()
    assert w.slots.channel(1).srv_ep == PROVED
    assert OWN_NAME in w.dns.calls


def test_the_address_of_the_own_name_in_the_snapshot_drops_the_substitution(w):
    s, _ = _named(w)
    s.delta(srv_ep=PROVED)
    s.delta(srv_ep=OWN_IP)
    s.settle()
    assert w.slots.channel(1).srv_ep is None


def test_an_own_name_that_does_not_resolve_leaves_the_key_untouched(w):
    """Свой адрес не узнать (DNS молчит) — «не знаю», а не «другой»: подстановка не кладётся и не снимается."""
    s, _ = _named(w)
    s.delta(srv_ep=PROVED)
    s.settle()
    w.dns.answers[OWN_NAME] = OSError("DUMMY timeout")
    w.clock.shift(minutes=11)                        # прежний ответ забыт — имя спрашивается снова
    s.delta(srv_ep="198.51.100.21")
    s.settle()
    assert w.slots.channel(1).srv_ep == PROVED, "подстановка сменилась, когда свой адрес не узнать"


def test_the_answer_of_the_name_is_remembered_and_a_failure_only_shortly(w):
    """Ответ помнится 10 минут по монотонным часам сборки, неудача — минуту: имя не спрашивается на каждый
    снимок, а молчащий DNS не держит подстановку долго."""
    s, _ = _named(w)
    s.delta(srv_ep=PROVED)
    s.delta(srv_ep=PROVED)
    s.settle()
    assert w.dns.calls.count(OWN_NAME) == 1, "имя спрашивается на каждый снимок"
    w.clock.shift(minutes=11)
    w.dns.answers[OWN_NAME] = OSError("DUMMY timeout")
    s.delta(srv_ep=PROVED)
    s.delta(srv_ep=PROVED)
    s.settle()
    assert w.dns.calls.count(OWN_NAME) == 2, "неудача спрошена снова раньше минуты"
    w.clock.shift(seconds=61)
    w.dns.answers[OWN_NAME] = [OWN_IP]
    s.delta(srv_ep=OWN_IP)
    s.settle()
    assert w.dns.calls.count(OWN_NAME) == 3 and w.slots.channel(1).srv_ep is None


def _commit_of(module):
    """Коммит нижнего модуля глазами планировщика (так его будит ядро)."""
    from awgbot.agent.kernel.db import DATA, Commit
    return Commit(DATA, frozenset({module}))
