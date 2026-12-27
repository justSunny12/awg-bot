"""SMB в туннеле, когда строки юнита обвязки не прочитаны (`gw.host.env()` отказал): «не узнать» — не «выключено» и
не «своих подсетей нет».

Цена ошибки: миг молчания службы хоста — и свой список SMB-серверов стирается и уходит серверу пустым: записи этого
шлюза пропадают у всех соседей (Finder перестаёт видеть NAS); серверу на записи соседей уходит «выключено», и он их
больше не шлёт; экран показывает «SMB выключен».
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.wire.gwchan import reasons

from ._make import NAS, Scene, handler, peer_svc, record, svc_stand, refusal


def _env_unread(scene: Scene) -> None:
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env", "unavailable", "connect"))


def _env_back(scene: Scene) -> None:
    from awgbot.agent.gw.host.model import Env
    scene.gw_host.reset("env").answer_with("env", lambda: Env(
        client_subnet="10.8.0.0/24", link_if="awg-gw", admin_ips=(), lan_mode=True,          # type: ignore[arg-type]
        lan_subnets=scene.lan_subnets, peer_lan_nets=scene.peer_nets, resolver="10.8.0.1",     # type: ignore[arg-type]
        channel_port=8787))                                                                   # type: ignore[arg-type]


def test_a_scan_over_an_unread_unit_keeps_the_own_list_and_sends_nothing(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.found = (NAS,)
    assert st.api.scan() is True
    sent = len(scene.said("svc"))
    _env_unread(scene)
    for _ in range(3):
        assert st.api.scan() is False, "юнит не прочитан — а обзор сказал, что список изменился"
    assert st.api.state().own == ("NAS",), "юнит не прочитан — а свой список стёрт"
    assert len(scene.said("svc")) == sent, "юнит не прочитан — а серверу ушёл (пустой) свой список"


def test_peer_records_over_an_unread_unit_are_a_host_refusal_and_stay(tmp_path):
    st, scene, part = svc_stand(tmp_path)
    first = peer_svc(record("192.168.60.10"))
    handler(part, "peer_svc")(first)
    puts = len(scene.puts())
    _env_unread(scene)
    handler(part, "peer_svc")(peer_svc())
    ack = scene.said("peer_svc_ack")[-1]
    assert ack["ok"] is False
    assert reasons.parse_reason("svc", ack.get("why")).c == "host", "юнит не прочитан — а серверу «выключено»"
    assert len(scene.puts()) == puts, "юнит не прочитан — а записи соседей переписаны"
    assert part.hello().get("svc_hash") == first["hash"], "юнит не прочитан — а применённые записи забыты"


def test_the_tick_step_over_an_unread_unit_keeps_the_last_state_and_says_unread(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.found = (NAS,)
    st.api.scan()
    before, _ = st.api.observe(scene.probe())
    assert before is not None and before.active is True
    _env_unread(scene)
    smb, checks = st.api.observe(scene.probe())
    assert smb == before, f"юнит не прочитан — а состояние {smb}, а не прежнее"
    (c,) = checks
    assert (c.code, c.ok, c.group) == ("smb_own", None, "svc"), c
    assert c.note is not None and c.note.code == "unread", c.note


def test_peer_records_refused_for_an_unread_unit_do_not_become_a_breakage(tmp_path):
    """«Не узнать» при записях соседей — повтор, а не поломка: когда юнит снова читается, проверка записей соседей не
    красная по памяти об этом отказе."""
    st, scene, part = svc_stand(tmp_path)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    _env_unread(scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.11", name="Other", host="other")))
    _env_back(scene)
    _, checks = st.api.observe(scene.probe())
    peers = [c for c in checks if c.code == "smb_peers"]
    assert all(c.ok is not False for c in peers), f"«не узнать» записано поломкой записей соседей: {peers}"


def _transit(scene: Scene, on: bool) -> None:
    _env_back(scene)
    env = scene.gw_host.env()
    scene.gw_host.reset("env").answer_with("env", lambda: replace(env, lan_mode=on))


def test_records_erased_with_the_transit_are_forgotten(tmp_path):
    """Выключение транзита стирает файл записей: помни шлюз прежний отпечаток — после включения сервер счёл бы записи
    стоящими, и имена соседних сетей не открывались бы. Забывает и слово сервера, и такт."""
    for by_word in (True, False):
        st, scene, part = svc_stand(tmp_path / str(by_word))
        handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
        assert part.hello().get("svc_hash")
        _transit(scene, False)
        if by_word:
            handler(part, "peer_svc")(peer_svc())
        else:
            st.api.observe(scene.probe())
        assert part.hello().get("svc_hash") == "", f"by_word={by_word}"


def test_an_unread_unit_and_a_busy_host_are_marked_for_a_retry(tmp_path):
    """Сервер то же за сессию второй раз не шлёт — просит шлюз."""
    st, scene, part = svc_stand(tmp_path)
    _env_unread(scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    assert scene.notes()[-1] == "io"
    _env_back(scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    assert scene.notes()[-1] == "", "применилось, а просьба осталась"
    scene.refuse("lan.services_put", "busy", "job")
    handler(part, "peer_svc")(peer_svc(record("192.168.60.11")))
    assert scene.notes()[-1] == "io"
    _, checks = st.api.observe(scene.probe())
    assert all(c.ok is not False for c in checks), "«занято» записано поломкой"
