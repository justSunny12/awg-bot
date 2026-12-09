"""Записи SMB соседних сетей от сервера (`peer_svc`): недоверие, чистка по подсетям соседей, ответ, отложенное.

Цена ошибки: запись с адресом вне подсетей соседей кладёт в резолвер шлюза имя, ведущее в чужую сеть (или в свою —
подмена); помощника нет — записи теряются до переподключения; поломка диска не отмечена — сервер не попросят
повторить; проверка SMB будит администратора тревогой.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import reasons
from awgbot.core.dns.model import SmbService
from awgbot.proto.errors import HostRefusal

from ._make import LAN4, Scene, handler, peer_svc, record, svc_stand


def _why(ack) -> str:
    return reasons.parse_reason("svc", ack.get("why")).c


def test_records_inside_the_peer_subnets_are_put_and_acked(tmp_path):
    st, scene, part = svc_stand(tmp_path)
    inside = record("192.168.60.10")
    body = peer_svc(inside)
    handler(part, "peer_svc")(body)
    want = SmbService(name="Media", host="media", addr="192.168.60.10", port=445)    # type: ignore[arg-type]
    assert scene.puts() == [((want,), (LAN4,))], "записи легли не с зонами обзора своей сети"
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
    ack = scene.said("peer_svc_ack")[-1]
    assert ack["ok"] is False
    why = reasons.parse_reason("svc", ack.get("why"))
    assert (why.c, why.k) == ("host", "no_helper"), "помощника нет — не тем кодом"
    scene.allow("lan.services_put")
    puts = len(scene.puts())
    st.api.observe(scene.probe())
    assert len(scene.puts()) == puts + 1, "помощник появился — отложенные записи так и не легли"
    assert {r.addr for r in scene.puts()[-1][0]} == {"192.168.60.10"}
    assert scene.said("peer_svc_ack")[-1]["ok"] is True, "серверу не ответили после отложенного применения"


def test_a_write_failure_says_write_and_marks_the_delivery_broken(tmp_path):
    """Поломка записи на шлюзе — входной файл помощнику не лёг (4.2.0: «ошибка записи файла»)."""
    scene = Scene()
    scene.svc_end = ("refused", "input_write")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    ack = scene.said("peer_svc_ack")[-1]
    assert ack["ok"] is False and _why(ack) == "write"
    assert scene.notes() and scene.notes()[-1] != "", "поломка на шлюзе не отмечена"


def test_no_space_on_the_gateway_is_marked_as_no_space(tmp_path):
    """Служба хоста не записала — нет места: отметка поломки — `no_space` (слово системы, не «ввод-вывод»)."""
    scene = Scene()
    scene.fail["lan.services_put"] = HostRefused(HostRefusal(op="lan.services_put", code="failed", why="write",
                                                             detail="ENOSPC"))
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    assert _why(scene.said("peer_svc_ack")[-1]) == "write"
    assert scene.notes()[-1] == "no_space"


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
    scene.svc_end = ("refused", "input_write")
    st, scene, part = svc_stand(tmp_path, scene)
    st.api.scan()
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    smb, checks = st.api.observe(scene.probe())
    assert all(c.group == "svc" for c in checks), "проверки не своей группы"
    assert st.events.kinds() == [], "SMB выпустил событие — проверки группы svc уведомлений не шлют"
    assert smb is not None and smb.broken != ""


def test_the_part_names_itself_and_its_word(tmp_path):
    _, _, part = svc_stand(tmp_path)
    assert part.name() == "gw.svc" and "peer_svc" in part.words()


def test_a_helper_refusal_by_content_is_not_marked_for_a_retry(tmp_path):
    """Помощник отказал и вернул файл (4.2.0: текст скрипта, не «ошибка записи») — повтором не лечится."""
    scene = Scene()
    scene.svc_end = ("refused", "write_reverted")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    assert scene.said("peer_svc_ack")[-1]["ok"] is False
    assert all(n == "" for n in scene.notes())


def test_when_the_channel_says_it_is_time_the_gateway_sends_its_own_list_again(tmp_path):
    """Просьба прислать записи снова — свой список `svc` заново: по нему сервер повторит записи соседей."""
    scene = Scene()
    scene.svc_end = ("refused", "input_write")
    st, scene, part = svc_stand(tmp_path, scene)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    st.api.observe(scene.probe())
    assert scene.said("svc") == [], "просьба ушла раньше, чем канал сказал «пора»"
    scene.channel.reset("retry_due").answer_with("retry_due", lambda delivery: delivery == "peer_svc")
    st.api.observe(scene.probe())
    assert len(scene.said("svc")) == 1, "шлюз не попросил записи снова своим списком"


@pytest.mark.parametrize(("served", "ok", "note"), [(True, True, "count"), (False, False, "missing"),
                                                    (None, None, "unread")])
def test_the_peer_records_check_asks_the_resolver_itself(tmp_path, served, ok, note):
    """Как в 4.2.0: применённые записи соседей проверяются живым вопросом своему резолверу; не ответил — «не
    проверено», а не «работает» по счёту применённых."""
    st, scene, part = svc_stand(tmp_path)
    handler(part, "peer_svc")(peer_svc(record("192.168.60.10")))
    scene.peers_served = served
    _, checks = st.api.observe(scene.probe())
    (c,) = [c for c in checks if c.code == "smb_peers"]
    assert (c.ok, c.note.code if c.note else None) == (ok, note)
    asked = [a for op, a in scene.journal if op == "dns.query_local"]
    assert asked and asked[-1]["name"] == "_smb._tcp.awg.internal" and asked[-1]["qtype"] == "PTR"
