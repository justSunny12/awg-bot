"""Записи SMB соседних сетей от сервера (`peer_svc`): недоверие, чистка по подсетям соседей, ответ, отложенное.

Цена ошибки: запись с адресом вне подсетей соседей кладёт в резолвер шлюза имя, ведущее в чужую сеть (или в свою —
подмена); помощника нет — записи теряются до переподключения; поломка диска не отмечена — сервер не попросят
повторить; проверка SMB будит администратора тревогой.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import reasons
from awgbot.core.dns.model import SmbService

from ._make import PEER_NET, Scene, handler, peer_svc, record, svc_stand


def _why(ack) -> str:
    return reasons.parse_reason("svc", ack.get("why")).c


def test_records_inside_the_peer_subnets_are_put_and_acked(tmp_path):
    st, scene, part = svc_stand(tmp_path)
    inside = record("192.168.60.10")
    body = peer_svc(inside)
    handler(part, "peer_svc")(body)
    want = SmbService(name="Media", host="media", addr="192.168.60.10", port=445)    # type: ignore[arg-type]
    assert scene.puts() == [((want,), (PEER_NET,))]
    ack = scene.said("peer_svc_ack")[-1]
    assert (ack["hash"], ack["ok"], ack["n"]) == (body["hash"], True, 1)


def test_an_smb_record_outside_the_peer_subnets_does_not_pass(tmp_path):
    st, scene, part = svc_stand(tmp_path)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10"), record("192.168.70.10", name="Evil", host="evil"),
                                       record("192.168.50.20", name="Own", host="own")))
    for recs, _ in scene.puts():
        addrs = {r.addr for r in recs}
        assert "192.168.70.10" not in addrs, "запись вне подсетей соседей легла в резолвер"
        assert "192.168.50.20" not in addrs, "запись со своим адресом легла как запись соседа"
    assert {r.addr for r in scene.puts()[-1][0]} == {"192.168.60.10"}, "годная запись рядом с чужой не легла"


def test_only_foreign_records_put_nothing_of_theirs(tmp_path):
    st, scene, part = svc_stand(tmp_path)
    handler(part, "peer_svc")(peer_svc(record("203.0.113.40")))
    assert all(recs == () for recs, _ in scene.puts())


def test_hello_names_the_applied_fingerprint(tmp_path):
    st, scene, part = svc_stand(tmp_path)
    body = peer_svc(record("192.168.60.10"))
    handler(part, "peer_svc")(body)
    assert part.hello().get("svc_hash") == body["hash"]


def test_records_wait_for_a_missing_helper_and_land_when_it_appears(tmp_path):
    scene = Scene()
    scene.refuse("lan.services_put", "unavailable", "script")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    assert scene.said("peer_svc_ack")[-1]["ok"] is False
    scene.allow("lan.services_put")
    puts = len(scene.puts())
    st.api.observe()
    assert len(scene.puts()) == puts + 1, "помощник появился — отложенные записи так и не легли"
    assert {r.addr for r in scene.puts()[-1][0]} == {"192.168.60.10"}
    assert scene.said("peer_svc_ack")[-1]["ok"] is True, "серверу не ответили после отложенного применения"


def test_a_write_failure_says_write_and_marks_the_delivery_broken(tmp_path):
    scene = Scene()
    scene.svc_end = ("refused", "write_reverted")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    ack = scene.said("peer_svc_ack")[-1]
    assert ack["ok"] is False and _why(ack) == "write"
    assert scene.notes() and scene.notes()[-1] != "", "поломка на шлюзе не отмечена"


def test_a_content_refusal_is_not_a_breakage_on_the_gateway(tmp_path):
    scene = Scene()
    scene.refuse("lan.services_put", "invalid", "shape")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    ack = scene.said("peer_svc_ack")[-1]
    assert ack["ok"] is False and _why(ack) == "form"
    assert all(n == "" for n in scene.notes()), "отказ по содержимому принят за поломку на шлюзе"


def test_an_applied_delivery_clears_the_mark(tmp_path):
    st, scene, part = svc_stand(tmp_path)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    assert scene.notes() and scene.notes()[-1] == ""


def test_svc_checks_never_notify(tmp_path):
    scene = Scene()
    scene.refuse("dns.mdns_browse")
    scene.svc_end = ("refused", "write_reverted")
    st, scene, part = svc_stand(tmp_path, scene)
    st.api.scan()
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    smb, checks = st.api.observe()
    assert all(c.group == "svc" for c in checks), "проверки не своей группы"
    assert st.events.kinds() == [], "SMB выпустил событие — проверки группы svc уведомлений не шлют"
    assert smb is not None and smb.broken != ""


def test_the_part_names_itself_and_its_word(tmp_path):
    _, _, part = svc_stand(tmp_path)
    assert part.name() == "gw.svc" and "peer_svc" in part.words()
