"""Три отказа безопасности входа: включение фильтра при sshd не на порту таблицы, снятие последнего адреса при именах
без адресов, отказ постановки после снятия записи; IPv6 в списке входа не принимается.

Цена ошибки: включённый фильтр пускает снаружи на порт, которого sshd не слушает, — администратор заперт; «не узнать»
порт sshd принято за «расхождения нет»; список из одного неразрешимого имени — вход открыт всем; отказ постановки
после записи звучит отказом, и повтор отвечает «такой нет»; по IPv6 к SSH пускается кто-то вопреки правилу.
"""
from __future__ import annotations

import pytest

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import OPEN_PORTS
from awgbot.core.fw.model import HOST_PORTS
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import CHAT, Names, fw_stand, last_put, off, on, tick


def _enable(st):
    st.act_as(CHAT)
    return st.api.enable()


def test_enable_refuses_when_sshd_listens_off_the_table_port(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"), sshd=[2222])
    with pytest.raises(ApiError) as e:
        _enable(st)
    assert (e.value.name, e.value.data) == ("failed", {"why": "port_drift", "table": 22, "listening": [2222]})
    assert st.api.enabled() is False and w.scene.puts() == [], "фильтр включён при расхождении порта"


def test_enable_refuses_when_the_sshd_port_is_unknown(tmp_path):
    st, _ = fw_stand(tmp_path, settings=off("192.0.2.10"), sshd=None)
    e = refused(lambda: _enable(st))
    assert (e.name, e.data.get("why")) == ("unavailable", "sshd"), "«не узнать» прошло включение"
    assert st.api.enabled() is False


def test_enable_while_the_port_changes_is_busy(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    w.sshd_changing = True
    with pytest.raises(ApiError) as e:
        _enable(st)
    assert (e.value.name, e.value.data) == ("busy", {"why": "job", "kind": "sshdport"})
    assert st.api.enabled() is False


@pytest.mark.parametrize("sshd", [[], [22], [22, 2222]], ids=["stopped", "same", "also"])
def test_enable_passes_when_sshd_is_stopped_or_on_the_table_port(tmp_path, sshd):
    st, _ = fw_stand(tmp_path, settings=off("192.0.2.10"), sshd=sshd)
    _enable(st)
    assert st.api.enabled() is True


def test_removing_the_last_address_beside_a_name_without_addresses_is_refused(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10", "never.example.org"))
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.allow_remove(["192.0.2.10"])
    assert (e.value.name, e.value.data.get("why")) == ("failed", "last_address"), "вход открыт всем"
    assert st.api.filter().allow == ["192.0.2.10", "never.example.org"], "список тронут при отказе"


def test_removing_an_address_beside_a_name_with_addresses_passes(tmp_path):
    st, _ = fw_stand(tmp_path, settings=on("192.0.2.10", "vpn.example.org"),
                     names=Names({"vpn.example.org": ["198.51.100.4"]}))
    st.act_as(CHAT)
    got = st.api.allow_remove(["192.0.2.10"])
    assert got.allow == ["vpn.example.org"] and got.applied is True


def test_removing_with_unknown_facts_writes_nothing(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10", "198.51.100.7"), sshd=None)
    w.scene.refuse("fw.host_accepted", "timeout", "")
    st.act_as(CHAT)
    e = refused(st.api.allow_remove, ["198.51.100.7"])
    assert e.name == "unavailable"
    assert st.api.filter().allow == ["192.0.2.10", "198.51.100.7"]


@pytest.mark.parametrize("settings", [on("192.0.2.10", "198.51.100.7"), off("192.0.2.10", "198.51.100.7")],
                         ids=["on", "off"])
def test_a_table_not_placed_after_removing_is_an_answer_not_a_refusal(tmp_path, settings):
    st, w = fw_stand(tmp_path, settings=settings)
    w.scene.refuse("fw.host_put")
    st.act_as(CHAT)
    got = st.api.allow_remove(["198.51.100.7"])
    assert (got.allow, got.applied) == (["192.0.2.10"], False)
    assert w.slots.calls_of("channel_touch"), "документ шлюзам не тронут"
    w.scene.allow("fw.host_put")
    tick(st)
    assert "198.51.100.7/32" not in [str(n) for n in last_put(w).ssh_allow4], "сверка не довела таблицу"


@pytest.mark.parametrize("entry", ["2001:db8::10", "2001:db8::/32"])
def test_an_ipv6_entry_is_refused_and_writes_nothing(tmp_path, entry):
    st, _ = fw_stand(tmp_path, settings=off())
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.allow_add([entry])
    assert (e.value.name, e.value.data.get("why"), e.value.data.get("shape")) == ("failed", "entry", "ipv6")
    assert st.api.filter().allow == []


def test_a_name_takes_only_its_ipv4_answers(tmp_path):
    names = Names({"vpn.example.org": ["198.51.100.4", "2001:db8::4"], "six.example.org": ["2001:db8::6"]})
    st, w = fw_stand(tmp_path, settings=on("vpn.example.org", "six.example.org"), names=names)
    got = st.api.resolved()
    assert got.allow4 == ["198.51.100.4/32"], "ответ AAAA встал адресом"
    assert got.unresolved == ["six.example.org"], "имя с одним AAAA сочтено разрешённым"
    tick(st)
    assert [str(n) for n in last_put(w).ssh_allow4] == ["198.51.100.4/32"]


def test_open_ports_above_the_limit_are_invalid_before_the_body():
    assert OPEN_PORTS == HOST_PORTS
    codec = MethodCodec(firewall_api.Api.open_ports_put, owner=firewall_api.__name__)
    with pytest.raises(ApiError) as e:
        codec.decode_params({"tcp": list(range(1, OPEN_PORTS + 2)), "udp": []})
    assert e.value.name == "invalid"


def test_enable_builds_one_table_and_reads_the_sshd_ports_once(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    before = len(w.sshd.calls_of("listening"))
    _enable(st)
    assert len(w.sshd.calls_of("listening")) - before == 1, "порты sshd прочитаны не один раз за включение"
    assert len(w.scene.puts()) == 1


def test_removing_builds_one_table_that_is_checked_and_placed(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10", "198.51.100.7"))
    before = len(w.sshd.calls_of("listening"))
    st.act_as(CHAT)
    st.api.allow_remove(["198.51.100.7"])
    assert len(w.sshd.calls_of("listening")) - before == 1, "таблица собрана дважды за снятие"


def test_removing_an_address_beside_a_name_held_by_the_accepted_table_passes(tmp_path):
    """Имя сейчас не разрешается, но стоит прежними адресами принятой таблицы — оно адрес, вход не открыт всем."""
    from awgbot.core.fw.model import HostNote
    names = Names()
    names.silent.add("home.example.org")

    def before(w) -> None:
        w.scene.accept(filter=True, ssh_allow4=("192.0.2.10", "198.51.100.7"),
                       ssh_notes=(HostNote(name="home.example.org", nets=("198.51.100.7",)),))
    st, _ = fw_stand(tmp_path, settings=on("192.0.2.10", "home.example.org"), names=names, prepare=before)
    st.act_as(CHAT)
    got = st.api.allow_remove(["192.0.2.10"])
    assert got.allow == ["home.example.org"]


def test_an_ipv6_entry_written_by_hand_is_not_in_the_list_and_is_said_once(tmp_path, caplog):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10", "2001:db8::77"))
    with caplog.at_level("WARNING", logger="awgbot.agent.firewall"):
        assert st.api.filter().allow == ["192.0.2.10"], "запись IPv6 видна в списке"
        tick(st)
        tick(st)
    assert sum("2001:db8::77" in r.getMessage() for r in caplog.records) == 1, "строка журнала не одна"
    assert "2001" not in " ".join(str(n) for n in last_put(w).ssh_allow4)
    st.act_as(CHAT)
    st.api.allow_add(["198.51.100.1"])
    assert "2001:db8::77" not in (st.base.conf.get_raw("app.firewall.ssh_allow") if hasattr(st.base.conf, "get_raw")
                                  else st.api.filter().allow)
