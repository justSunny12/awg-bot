"""Сверка пиров `peers.sweep`: стёртый пир устройства возвращается, чужой — в карантин или снимается, зонды кворума
не трогаются, нечитаемый конфиг — «не знаю», при следовании за парой — ничего.

Цена ошибки: устройство, чей пир стёрли руками, перестаёт работать, пока администратор не заметит (или — как
раньше — запись устройства снимается и человек теряет конфиг); пир, дописанный кем-то в конфиг, тихо работает
мимо учёта; чужой пир с адресом устройства отнимает у устройства трафик; ответчик кворума уходит в карантин и
кворум сервера рассыпается; ошибка чтения конфига принимается за «пиров нет» и все устройства «возвращаются»;
сервер, следующий за парой, решает об устройствах за второй сервер.
"""
from __future__ import annotations

from awgbot.agent.peers.model import Back, Taken, Unknown
from awgbot.core.iface.model import Peer

from . import _make
from ._make import MAIN, MOVING, Dev

EDITED, FOREIGN = "evt_interface_config_edited", "evt_interface_foreign_peer_found"


def _ids(event) -> list[int]:
    return [d["id"] for d in event.fields["devices"]]


def test_all_in_place_is_nothing_to_do(tmp_path):
    a, b = Dev(1, "10.8.1.2"), Dev(2, "10.8.1.3")
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), a, b), devices=[a, b])
    got = st.api.sweep()
    assert (got.back, got.unknown, got.taken, got.unread, got.following) == ([], [], [], [], False)
    assert ports.scene.writes() == [], "сверка без расхождений писала в конфиг"
    assert st.events.kinds() == [], "сверка без расхождений сказала что-то"


def test_an_erased_device_peer_is_returned_with_one_rebuild_and_the_device_stays(tmp_path):
    a, b = Dev(1, "10.8.1.2", name="Ноутбук"), Dev(2, "10.8.1.3")
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), b), devices=[a, b])
    got = st.api.sweep()
    rebuilds = ports.scene.calls("iface.rebuild")
    assert len(rebuilds) == 1, "возврат — не одним вызовом на интерфейс"
    assert rebuilds[0]["iface"] == MAIN
    assert rebuilds[0]["back"] == (Peer(pub=a.pub, psk=a.psk, ips=("10.8.1.2/32",)),), \
        "возвращён не тот пир или не с ключами устройства"
    assert got.back == [Back(device=1, name="Ноутбук", iface=MAIN)]
    assert [op for op in ports.devices.ops() if op not in ("wire", "secret", "quarantine")] == [], \
        "сверка тронула запись устройства"


def test_a_return_is_one_restored_event_naming_the_devices(tmp_path):
    a, b = Dev(1, "10.8.1.2"), Dev(2, "10.8.1.3")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a, b])
    st.api.sweep()
    assert st.events.kinds() == [(EDITED, "restored")], "возврат сказан не одним событием на интерфейс"
    ev = st.events.of(EDITED)[0]
    assert (ev.fields["iface"], sorted(_ids(ev)), ev.fields["count"]) == (MAIN, [1, 2], 2)


def test_the_restored_event_names_sixteen_devices_and_counts_all(tmp_path):
    devs = [Dev(i, f"10.8.1.{i + 1}") for i in range(1, 21)]
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=devs)
    st.api.sweep()
    ev = st.events.of(EDITED)[0]
    assert len(ev.fields["devices"]) == 16 and ev.fields["count"] == 20, "перечень не до 16 или счёт не всех"
    assert len(ports.scene.calls("iface.rebuild")) == 1 and len(ports.scene.calls("iface.rebuild")[0]["back"]) == 20


def test_a_second_sweep_after_a_return_does_nothing(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    st.api.sweep()
    st.events.clear()
    got = st.api.sweep()
    assert got.back == [] and len(ports.scene.calls("iface.rebuild")) == 1, "возвращённый пир возвращается снова"
    assert st.events.kinds() == []


def test_a_refused_return_keeps_the_device_says_nothing_and_is_retried(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    ports.scene.refuse("iface.rebuild", "failed", "exit")
    got = st.api.sweep()
    assert got.back == [], "неудавшийся возврат назван возвратом"
    assert st.events.of(EDITED) == [], "событие о возврате, которого не было"
    ports.scene.allow("iface.rebuild")
    got = st.api.sweep()
    assert got.back == [Back(device=1, name=a.wire().name, iface=MAIN)], "возврат не повторён следующей сверкой"
    assert st.events.kinds() == [(EDITED, "restored")]


def test_each_device_is_returned_on_its_own_interface(tmp_path):
    a, b = Dev(1, "10.8.1.2"), Dev(2, "10.8.2.2", iface=MOVING)
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), _make.moving_box(), devices=[a, b])
    _make_moving(st, ports)
    st.api.sweep()
    by_iface = {c["iface"]: [p.pub for p in c["back"]] for c in ports.scene.calls("iface.rebuild")}
    assert by_iface == {MAIN: [a.pub], MOVING: [b.pub]}, "пир возвращён не на свой интерфейс"


def _make_moving(st, ports) -> None:
    """Завести интерфейс окна переезда операцией договора (`iface_define`), чтобы сверка его обходила."""
    from awgbot.core.iface.model import Defined
    from awgbot.core.job.model import Job, Started
    from awgbot.core.model import Ran
    host = ports.scene.host
    host.answer("iface.define", Started(job="0123456789abcdef"))
    host.answer("job.wait", Job(id="0123456789abcdef", kind="ifdefine", ran=Ran(end="ok", how="created")))
    host.answer("iface.define_result", Defined(created=True, port=51821))
    st.api.iface_define(MOVING, "10.8.2", 51821)


# ── чужие пиры ───────────────────────────────────────────────────────────────

def test_a_foreign_peer_is_quarantined_then_put_into_the_model_with_an_urgent_alarm(tmp_path):
    a = Dev(1, "10.8.1.2")
    box = _make.placed(_make.main_box(), a)
    stranger = _make.key(0x33)
    box.file[stranger] = ("10.8.1.77/32",)
    box.kernel.add(stranger)
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    got = st.api.sweep()
    q = ports.scene.calls("devices.quarantine")
    assert [(c["public_key"], c["address"], c["iface"]) for c in q] == [(stranger, "10.8.1.77", MAIN)]
    assert q[0]["preshared_key"] == _make.SERVER_PSK, "карантин без общего ключа сервера"
    puts = ports.scene.calls("iface.peer_put")
    assert [(c["iface"], c["peer"].pub, c["peer"].ips) for c in puts] == [(MAIN, stranger, ("10.8.1.77/32",))], \
        "чужой пир не записан в модель службы хоста — пересборка его выбросит"
    assert ports.scene.writes().index("devices.quarantine") < ports.scene.writes().index("iface.peer_put"), \
        "пир в модели раньше записи карантина"
    assert got.unknown == [Unknown(device=901, address="10.8.1.77", iface=MAIN)]
    assert st.events.kinds() == [(FOREIGN, "quarantined")], "тревога о чужом пире не та или лишнее событие"
    assert st.events.of(FOREIGN)[0].fields == {"address": "10.8.1.77"}


def test_a_foreign_peer_on_a_device_address_is_dropped_and_the_device_keeps_its_address(tmp_path):
    a = Dev(1, "10.8.1.2")
    box = _make.placed(_make.main_box(), a)
    stranger = _make.key(0x34)
    box.file[stranger] = ("10.8.1.2/32",)
    box.kernel.add(stranger)
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    got = st.api.sweep()
    assert [(c["iface"], c["pub"]) for c in ports.scene.calls("iface.peer_del")] == [(MAIN, stranger)], \
        "чужой пир на адресе устройства не снят"
    assert ports.scene.calls("iface.peer_put") == [], "чужой пир на занятом адресе записан в модель"
    assert got.taken == [Taken(address="10.8.1.2", iface=MAIN, device=1)] and got.unknown == []
    assert st.events.kinds() == [(FOREIGN, "taken")]
    ev = st.events.of(FOREIGN)[0]
    assert ev.fields["address"] == "10.8.1.2" and ev.fields["device"]["id"] == 1, "тревога не называет чей адрес"
    assert a.pub in box.file and a.pub in box.kernel, "снятие чужого задело пир устройства"


def test_erased_peers_are_returned_before_strangers_are_judged(tmp_path):
    """Пир устройства забирает свой адрес в ядре раньше, чем сверка решает о чужом с тем же адресом."""
    a = Dev(1, "10.8.1.2")
    box = _make.main_box()
    stranger = _make.key(0x35)
    box.file[stranger] = ("10.8.1.2/32",)
    box.kernel.add(stranger)
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    got = st.api.sweep()
    w = ports.scene.writes()
    assert w[0] == "iface.rebuild", f"сначала не возврат стёртых: {w}"
    assert "iface.peer_del" in w, "чужой на адресе устройства не снят"
    assert got.back and got.taken, "сверка не вернула стёртое или не сняла чужое"


def test_a_probe_peer_of_the_quorum_is_not_a_device_and_not_a_stranger(tmp_path):
    box = _make.main_box()
    probe = _make.key(0x50)
    box.file[probe] = ("169.254.88.10/32",)
    box.kernel.add(probe)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.unknown == [] and got.taken == [], "зонд кворума принят за чужой пир"
    assert ports.scene.writes() == [] and st.events.kinds() == [], "зонд кворума тронут сверкой"


def test_a_block_peer_that_routes_something_else_too_is_a_stranger(tmp_path):
    box = _make.main_box()
    odd = _make.key(0x51)
    box.file[odd] = ("169.254.88.11/32", "10.8.1.90/32")
    box.kernel.add(odd)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    st.api.sweep()
    assert st.events.kinds() == [(FOREIGN, "quarantined")], "пир с адресом блока и ещё чем-то — не чужой"


# ── «не знаю» и следование ───────────────────────────────────────────────────

def test_an_unread_conf_is_skipped_whole_and_named(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(unreadable=True), devices=[a])
    got = st.api.sweep()
    assert got.unread == [MAIN], "нечитаемый интерфейс не назван"
    assert got.back == [] and ports.scene.writes() == [], "нечитаемый конфиг принят за «пиров нет»"
    assert st.events.kinds() == []


def test_one_unread_interface_does_not_stop_the_other(tmp_path):
    a, b = Dev(1, "10.8.1.2"), Dev(2, "10.8.2.2", iface=MOVING)
    st, ports = _make.peers_stand(tmp_path, _make.main_box(unreadable=True), _make.moving_box(), devices=[a, b])
    _make_moving(st, ports)
    got = st.api.sweep()
    assert got.unread == [MAIN]
    assert [c["iface"] for c in ports.scene.calls("iface.rebuild")] == [MOVING], "второй интерфейс не сверен"


def test_while_following_the_pair_the_sweep_returns_adds_and_drops_nothing(tmp_path):
    a = Dev(1, "10.8.1.2")
    box = _make.main_box()
    stranger = _make.key(0x36)
    box.file[stranger] = ("10.8.1.70/32",)
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    ports.following.reset("following").answer("following", True)
    got = st.api.sweep()
    assert got.following is True
    assert (got.back, got.unknown, got.taken) == ([], [], []), "при следовании сверка решала об устройствах"
    assert ports.scene.writes() == [] and st.events.kinds() == [], "при следовании сверка писала или говорила"


def test_the_startup_step_sweeps_and_says_restored_only_when_it_returned_peers(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    ran = st.start()
    assert "peers.sweep" in ran, "шага старта «сверка» нет"
    assert len(ports.scene.calls("iface.rebuild")) == 1 and st.events.kinds() == [(EDITED, "restored")]
    st.events.clear()
    for step in _make.rebuild(st, ports).starts:
        step.run()
    assert [k for k in st.events.kinds() if k[0] == EDITED] == [], "старт без расхождений сказал о правке"
