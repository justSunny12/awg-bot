"""Сверка пиров на краях: чужой пир не с одним адресом подсети, запись вне подсети, пачка возврата под `invalid`,
адрес из любой строки `AllowedIPs`, пауза повтора недоведённой сверки, события сделанного на хосте при сорванной
транзакции, «AWG лежит» только по `failed`.

Цена ошибки: чужой пир вне подсети встаёт в карантин, служба хоста его не принимает, и с той поры общая пачка
возврата отвергается целиком — стёртые пиры настоящих устройств не возвращаются никогда, а сверка крутится каждые
десять секунд с предупреждением и полным чтением устройств; чужой пир с IPv6 в первой строке работает мимо учёта;
стойкий отказ службы хоста заполняет журнал тысячами строк в сутки; событие о возврате или снятии теряется, а
повтор его уже не увидит; запрет или неверный вызов службы хоста показан всем как «AWG лежит».
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.peers.model import Back, Unknown

from . import _make
from ._make import MAIN, Dev

EDITED, FOREIGN = "evt_interface_config_edited", "evt_interface_foreign_peer_found"
DOWN = "evt_interface_service_down"


def _stranger(box, n: int, *lines: str) -> str:
    pub = _make.key(n)
    box.file[pub] = tuple(lines)
    box.kernel.add(pub)
    return pub


# ── чужой пир не с одним адресом подсети ─────────────────────────────────────

@pytest.mark.parametrize("line", ["192.168.50.7/32", "0.0.0.0/0", "10.8.1.0/28"])
def test_a_foreign_peer_outside_the_subnet_is_removed_and_never_quarantined(tmp_path, line):
    a, b = Dev(1, "10.8.1.2"), Dev(2, "10.8.1.3")
    box = _make.placed(_make.main_box(), a)
    pub = _stranger(box, 0x36, line)
    st, ports = _make.peers_stand(tmp_path, box, devices=[a, b])
    got = st.api.sweep()
    assert ports.scene.calls("devices.quarantine") == [], "пир, которого модель не примет, записан в карантин"
    assert [(c["iface"], c["pub"]) for c in ports.scene.calls("iface.peer_del")] == [(MAIN, pub)], "чужой не снят"
    assert pub not in box.file and pub not in box.kernel
    assert got.back == [Back(device=2, name="dev2", iface=MAIN)], "стёртый пир устройства не вернулся рядом с чужим"
    assert got.unknown == [] and st.events.kinds() == [(EDITED, "restored"), (FOREIGN, "removed")]


def test_a_quarantine_record_outside_the_subnet_does_not_hold_back_the_erased_peers(tmp_path):
    """Запись карантина вне подсети (заведена до правила) — «устройство без пира» навсегда: в пачку возврата она не
    идёт, и сверка о ней больше не ходит к службе хоста."""
    a, q = Dev(1, "10.8.1.2"), Dev(900, "192.168.50.7", profile=1)
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a, q])
    got = st.api.sweep()
    assert got.back == [Back(device=1, name="dev1", iface=MAIN)], "запись вне подсети отравила пачку возврата"
    assert [[p.pub for p in c["back"]] for c in ports.scene.calls("iface.rebuild")] == [[a.pub]]
    st.api.sweep()
    assert len(ports.scene.calls("iface.rebuild")) == 1, "запись вне подсети возвращается каждой сверкой"


def test_a_batch_refused_as_invalid_is_returned_peer_by_peer(tmp_path):
    a, b = Dev(1, "10.8.1.2"), Dev(2, "10.8.1.3")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a, b])
    ports.scene.bad.add(b.pub)
    got = st.api.sweep()
    assert got.back == [Back(device=1, name="dev1", iface=MAIN)], "один негодный пир держит возврат остальных"
    assert [ev.fields["count"] for ev in st.events.of(EDITED)] == [1]
    _make.watch(st, ports, ("DUMMY-r1", False, True), ("DUMMY-r1", False, True))
    assert len(ports.scene.calls("iface.rebuild")) == 3, "отказ `invalid` повторяется — повтор его не лечит"


def test_the_address_is_found_in_any_line_and_ipv6_does_not_hide_it(tmp_path):
    box = _make.main_box()
    pub = _stranger(box, 0x37, "fd00::5/128", "10.8.1.77/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.unknown == [Unknown(device=901, address="10.8.1.77", iface=MAIN)], "IPv6 первым спрятал чужой пир"
    assert [(c["peer"].pub, c["peer"].ips) for c in ports.scene.calls("iface.peer_put")] == [(pub, ("10.8.1.77/32",))]
    assert st.events.kinds() == [(FOREIGN, "quarantined")]


# ── пауза повтора и одна строка на причину ───────────────────────────────────

def test_a_stubborn_refusal_is_retried_with_a_growing_pause_and_logged_once(tmp_path, caplog):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    ports.scene.refuse("iface.rebuild", "failed", "exit")
    caplog.set_level(logging.WARNING, logger="awgbot.agent.peers")
    wires = ports.devices.ops().count("wire")
    _make.watch(st, ports, ("DUMMY-r1", True, False), *[("DUMMY-r1", False, True)] * 30)
    rebuilds = len(ports.scene.calls("iface.rebuild"))
    assert 4 <= rebuilds <= 6, f"повтор недоведённой сверки без паузы: {rebuilds} на 31 ответ"
    assert ports.devices.ops().count("wire") - wires == rebuilds, "устройства читаются и без сверки"
    said = [r for r in caplog.records if r.name == "awgbot.agent.peers" and "не возвращены" in r.getMessage()]
    assert len(said) == 1, f"строка об отказе — на каждый повтор: {len(said)}"


def test_a_hand_edit_is_swept_at_once_during_the_pause(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    ports.scene.refuse("iface.rebuild", "failed", "exit")

    def edit():
        ports.scene.allow("iface.rebuild")
        return ("DUMMY-r2", True, True)
    _make.watch(st, ports, ("DUMMY-r1", True, False), ("DUMMY-r1", False, True), edit)
    assert len(ports.scene.calls("iface.rebuild")) == 3, "правка руками ждёт паузы повтора"
    assert st.events.kinds() == [(EDITED, "restored")]


# ── служба хоста вне транзакции, события сделанного не теряются ──────────────

def test_the_quarantine_peer_is_put_after_its_record_and_alarm_are_committed(tmp_path):
    box = _make.main_box()
    _stranger(box, 0x38, "10.8.1.77/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    seen: list[int] = []
    check = ports.scene._check

    def at_put(box, op, peers):
        if op == "iface.peer_put":
            seen.append(len(st.events.of(FOREIGN)))             # выпущенное видно только после фиксации
        return check(box, op, peers)
    ports.scene._check = at_put
    st.api.sweep()
    assert seen == [1], "служба хоста зовётся из открытой транзакции записи карантина"


def _fail_once(st, monkeypatch, variant: str) -> None:
    emit = st.events.emit
    left = [1]

    def flaky(kind, variant_=..., *a, **kw):
        if variant_ == variant and left:
            left.pop()
            raise RuntimeError("DUMMY: транзакция не прошла")
        return emit(kind, variant_, *a, **kw)
    monkeypatch.setattr(st.events, "emit", flaky)


def test_a_taken_alarm_survives_a_failed_transaction(tmp_path, monkeypatch):
    a = Dev(1, "10.8.1.2")
    box = _make.placed(_make.main_box(), a)
    _stranger(box, 0x39, "10.8.1.2/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    _fail_once(st, monkeypatch, "taken")
    with pytest.raises(RuntimeError):
        st.api.sweep()
    assert len(ports.scene.calls("iface.peer_del")) == 1
    st.api.sweep()
    assert st.events.kinds() == [(FOREIGN, "taken")], "тревога о снятом чужом пропала с сорванной транзакцией"


def test_a_restored_event_survives_a_failed_transaction(tmp_path, monkeypatch):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    _fail_once(st, monkeypatch, "restored")
    with pytest.raises(RuntimeError):
        st.api.sweep()
    st.api.sweep()
    assert len(ports.scene.calls("iface.rebuild")) == 1
    assert st.events.kinds() == [(EDITED, "restored")], "событие о возврате пропало с сорванной транзакцией"


# ── «AWG лежит» — только `failed` ────────────────────────────────────────────

@pytest.mark.parametrize("code", ["denied", "invalid", "limit", "stale"])
def test_only_failed_means_awg_is_down(tmp_path, code):
    st, ports = _make.peers_stand(tmp_path)
    st.tick("peers.alive")
    ports.scene.refuse("iface.show", code, "DUMMY")
    st.tick("peers.alive")
    assert st.events.kinds() == [], f"отказ `{code}` назван падением AWG"
    assert st.api.alive().ok is True, f"отказ `{code}` стёр прежний замер"
