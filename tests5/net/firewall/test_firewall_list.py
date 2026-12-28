"""Действия фильтра входа: включить, выключить, добавить и убрать адреса, порт входа, прочие открытые порты.

Цена ошибки: служба хоста таблицу не поставила, а настройка уже «включено» — экран врёт, следующая сверка
закрывает вход неожиданно; убран последний адрес при включённом фильтре — вход снаружи закрыт всем; с
терминала сужение без пробы — администратор отрезает себя от SSH; туннельный адрес, добавленный при
выключенном фильтре, не действует до включения; запись не по форме пишется в настройки и роняет сверку.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.firewall.model import EntryShape
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import CHAT, TERMINAL, fw_stand, last_put, nets, off, on, ports_of, tick


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def test_enable_places_the_filter_at_once(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    st.act_as(CHAT)
    st.api.enable()
    assert st.api.filter().enabled is True
    assert last_put(w).filter is True


def test_enable_with_an_empty_list_is_refused_and_changes_nothing(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.enable()
    assert _why(e) == ("failed", "no_address")
    assert st.api.filter().enabled is False and w.scene.puts() == []


def test_a_refused_placement_at_enable_takes_the_setting_back(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    w.scene.refuse("fw.host_put")
    st.act_as(CHAT)
    e = refused(st.api.enable)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "fw.host_put")
    assert st.api.filter().enabled is False, "таблица не встала, а настройка осталась «включено»"


def test_disable_keeps_nat_and_the_tunnel_rule(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(CHAT)
    got = st.api.disable()
    assert got.applied is True
    spec = last_put(w)
    assert spec.filter is False and spec.nat is True
    assert spec.tunnel_admin4, "выключение фильтра сняло правило входа из туннеля"
    assert st.api.filter().enabled is False


def test_disable_switches_the_setting_off_even_when_the_table_is_refused(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    w.scene.refuse("fw.host_put")
    st.act_as(CHAT)
    got = st.api.disable()
    assert got.applied is False, "непоставленная таблица названа поставленной"
    assert st.api.filter().enabled is False, "выключение не прошло из-за отказа службы хоста"


@pytest.mark.parametrize("act", ["disable", "allow_add", "allow_remove", "ssh_port_put"])
def test_a_setting_that_cannot_be_written_leaves_the_table_of_the_host(tmp_path, monkeypatch, act):
    """Файл настроек сломан руками: отказ «не сохранено» — и фильтр на хосте тот же, что показывает экран."""
    from awgbot.agent.kernel.errors import ConfUnwritable
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10", "192.0.2.11"))
    st.api.sync()
    stood, n = w.scene.accepted, len(w.scene.puts())

    def broken(*_a: object, **_kw: object) -> None:
        raise ConfUnwritable("agent/network.yaml", 2)
    monkeypatch.setattr(st.conf, "put", broken)
    st.act_as(CHAT)
    args = {"disable": (), "allow_add": (["198.51.100.7"],), "allow_remove": (["192.0.2.10"],), "ssh_port_put": (2222,)}[act]
    with pytest.raises(ConfUnwritable):
        getattr(st.api, act)(*args)
    assert w.scene.accepted == stood and len(w.scene.puts()) == n and stood is not None and stood.filter


def test_adding_applies_at_once_and_answers_the_list(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(TERMINAL)
    got = st.api.allow_add(["198.51.100.0/24"])
    assert got.applied is True and got.entries == ["192.0.2.10", "198.51.100.0/24"]
    assert st.api.filter().allow == ["192.0.2.10", "198.51.100.0/24"]
    assert nets(last_put(w).ssh_allow4) == nets(["192.0.2.10", "198.51.100.0/24"])


def test_adding_known_entries_with_the_filter_on_still_places_the_table(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(CHAT)
    st.api.allow_add(["192.0.2.10"])
    assert w.scene.puts(), "при включённом фильтре таблица не поставлена, когда добавлять нечего"
    assert st.api.filter().allow == ["192.0.2.10"]


def test_a_tunnel_address_added_with_the_filter_off_opens_the_tunnel_at_once(tmp_path):
    """Туннельный адрес действует при любом положении фильтра — значит, и добавление его без фильтра ставит
    таблицу тем же вызовом."""
    st, w = fw_stand(tmp_path, settings=off())
    st.act_as(CHAT)
    got = st.api.allow_add(["10.8.1.50"])
    assert got.applied is True
    spec = last_put(w)
    assert spec.filter is False and nets(spec.tunnel_ssh4) == nets(["10.8.1.50"])


def test_a_refused_placement_at_adding_keeps_the_entry_and_says_so(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    w.scene.refuse("fw.host_put")
    st.act_as(CHAT)
    got = st.api.allow_add(["198.51.100.7"])
    assert got.applied is False, "непоставленная таблица названа поставленной"
    assert "198.51.100.7" in st.api.filter().allow, "добавление заперли отказом службы хоста"


@pytest.mark.parametrize("entry", ["not an address", "198.51.100.0/40", "nodot", "2001:db8::1%eth0"])
def test_an_entry_out_of_shape_writes_nothing_and_is_named(tmp_path, entry):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.allow_add(["198.51.100.7", entry])
    assert _why(e) == ("failed", "entry") and e.value.data.get("entry") == entry
    assert e.value.data.get("shape") in get_args(EntryShape)
    assert st.api.filter().allow == ["192.0.2.10"], "пачка с записью не по форме записана частью"
    assert w.scene.puts() == []


@pytest.mark.parametrize("entry", ["192.0.2.10", "198.51.100.0/24", "vpn.example.org", "-bad-.example.org"])
def test_the_list_takes_an_address_a_net_and_a_host_name(tmp_path, entry):
    st, _ = fw_stand(tmp_path, settings=off())
    st.act_as(CHAT)
    assert entry in st.api.allow_add([entry]).entries


@pytest.mark.parametrize("actor", [CHAT, TERMINAL])
def test_removing_goes_at_once_from_any_channel(tmp_path, actor):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10", "198.51.100.7"))
    st.act_as(actor)
    got = st.api.allow_remove(["198.51.100.7"])
    assert got.allow == ["192.0.2.10"]
    assert st.api.filter().allow == ["192.0.2.10"]
    assert nets(last_put(w).ssh_allow4) == nets(["192.0.2.10"])


def test_with_the_filter_off_removing_from_the_terminal_is_at_once_and_the_last_address_may_go(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    st.act_as(TERMINAL)
    got = st.api.allow_remove(["192.0.2.10"])
    assert got.allow == []


def test_the_last_address_with_the_filter_on_is_refused(tmp_path):
    st, _ = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.allow_remove(["192.0.2.10"])
    assert _why(e) == ("failed", "last_address")
    assert st.api.filter().allow == ["192.0.2.10"]


def test_removing_what_is_not_there_is_refused(tmp_path):
    st, _ = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(CHAT)
    with pytest.raises(ApiError) as e:
        st.api.allow_remove(["198.51.100.99"])
    assert _why(e) == ("failed", "absent")


def test_the_table_port_is_put_by_one_call_and_the_answer_is_the_old_port(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"), sshd=[22])
    assert st.api.ssh_port_put(2222) == 22
    assert st.api.filter().ssh_port == 2222 and last_put(w).ssh_port == 2222


def test_a_refused_placement_of_the_table_port_takes_the_setting_back(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    w.scene.refuse("fw.host_put")
    e = refused(st.api.ssh_port_put, 2222)
    assert (e.name, e.data.get("via")) == ("unavailable", "core")
    assert st.api.filter().ssh_port == 22, "таблица не встала, а порт уже записан"


@pytest.mark.parametrize("sshd", [[22], None])
def test_a_return_to_the_port_of_sshd_keeps_the_setting_even_when_the_table_did_not_stand(tmp_path, sshd):
    """Возврат после отказа sshd (порт 2222 стоит, sshd остался на 22) — `settled`: настройка обязана вернуться и
    при отказе службы хоста — таблицу доведёт сверка; и при лежащей службе хоста (порт sshd не узнать)."""
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"), sshd=[22])
    assert st.api.ssh_port_put(2222) == 22
    assert set(last_put(w).tunnel_ssh_ports) == {22, 2222}
    w.sshd_ports = sshd
    w.scene.refuse("fw.host_put")
    e = refused(lambda: st.api.ssh_port_put(22, settled=True))
    assert (e.name, e.data.get("via")) == ("unavailable", "core")
    assert st.api.filter().ssh_port == 22, "возврат порта после отказа sshd «не встал» в настройке"
    w.scene.allow("fw.host_put")
    w.sshd_ports = [22]
    tick(st)
    assert last_put(w).ssh_port == 22, "сверка не довела таблицу до порта sshd"


@pytest.mark.parametrize("sshd", [[2222], None])
def test_a_step_forward_that_did_not_stand_takes_the_setting_back_whatever_sshd_listens(tmp_path, sshd):
    """Без `settled` (шаг вперёд) отказ постановки возвращает настройку всегда — догадки по фактам sshd нет."""
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"), sshd=[22])
    w.sshd_ports = sshd
    w.scene.refuse("fw.host_put")
    refused(st.api.ssh_port_put, 2222)
    assert st.api.filter().ssh_port == 22, "шаг вперёд не встал, а настройка осталась на нём"


@pytest.mark.parametrize(("sshd", "held"), [([2222], {2222}), ([22, 2222], {22, 2222}), ([22], {22, 2222}),
                                            (None, {22, 2222}), ([], {2222})],
                         ids=["moved", "both", "old", "unread", "stopped"])
def test_settling_on_the_port_already_set_places_the_table_by_the_ports_of_sshd(tmp_path, sshd, held):
    """Таблица нового порта собрана, пока sshd слушал прежний, и держит оба. Прежний уходит, только когда sshd
    прочитан и там его нет."""
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"), sshd=[22])
    st.api.ssh_port_put(2222)
    w.sshd_ports = sshd
    assert st.api.ssh_port_put(2222, settled=True) == 2222
    assert ports_of(last_put(w)) == held and last_put(w).ssh_port == 2222


def test_a_step_forward_to_the_port_already_set_touches_nothing(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"), sshd=[22])
    assert st.api.ssh_port_put(22) == 22 and w.scene.puts() == []


def test_a_hand_edit_of_the_list_places_the_table_by_the_reaction(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    react = st.built.setting_reacts.get("app.firewall.ssh_allow")
    assert react is not None, "правка списка в файле руками не ставит таблицу"
    st.conf.change("app.firewall.ssh_allow", ["192.0.2.10", "198.51.100.7"])
    react()
    assert nets(last_put(w).ssh_allow4) == nets(["192.0.2.10", "198.51.100.7"])


def test_a_removal_with_the_filter_off_is_not_refused_by_the_table(tmp_path):
    """Как в 4.2.0: при выключенном фильтре удаление записи из чата от службы хоста не зависит — запись убрана,
    отказа нет (повтор ответил бы «такой нет»); таблицу доведёт сверка."""
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10", "198.51.100.7"))
    w.scene.refuse("fw.host_put")
    st.act_as(CHAT)
    got = st.api.allow_remove(["198.51.100.7"])
    assert got.allow == ["192.0.2.10"]
    assert st.api.filter().allow == ["192.0.2.10"]
