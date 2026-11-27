"""Чтения `firewall`, соперники, замечания при запуске, «вход открыт всем» раз на состав имён, исполнения портов
`routing.Nat` и `slots.Filter`.

Цена ошибки: служба хоста не ответила, а экран пишет «таблицы нет» и предлагает поставить её заново; включённый
ufw не замечен — его правила тихо перекрывают наши; предупреждение «вход открыт всем» приходит каждые пять
минут или не приходит на новый состав имён; предпросмотр что-то меняет на хосте; самопроверка маршрутизации на
незнании называет маскарад отсутствующим и выключает доступ через шлюзы.
"""
from __future__ import annotations

import pytest

from awgbot.agent.firewall.model import Rivals
from awgbot.core.host.model import Rivals as HostRivals
from tests5.kit import refused

from ._make import ADMIN, CHAT, SUBNET, TERMINAL, Names, filter_port, fw_stand, nat_port, nets, off, on, tick

OPEN = "evt_firewall_ssh_open_to_all"


def test_the_table_reads_the_host_and_names_the_rule(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("10.8.1.50"), sshd=[22, 2222])
    st.api.sync()
    got = st.api.table()
    assert (got.present, got.current, got.nat, got.trial_left, got.try_over) == (True, True, True, 0, False)
    assert nets(got.admins) == nets([ADMIN]) and nets(got.admins_live or []) == nets([ADMIN])
    assert nets(got.tunnel4) == nets(["10.8.1.50"]) and set(got.tunnel_ports) == {22, 2222}
    assert nets([SUBNET]) <= nets(got.tunnel_nets4)


def test_the_table_before_any_placement_is_absent_and_the_admin_set_is_none(tmp_path):
    st, _ = fw_stand(tmp_path, settings=off())
    got = st.api.table()
    assert got.present is False and got.admins_live is None, "набора нет — а показан пустым"


def test_a_refused_host_state_is_a_refusal_not_an_absent_table(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    w.scene.refuse("fw.host_state", "unavailable", "connect")
    e = refused(st.api.table)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "fw.host_state")


def test_the_table_tells_how_long_the_trial_has_left(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10", "198.51.100.7"))
    st.api.sync()
    st.act_as(TERMINAL)
    st.api.trial_start(["192.0.2.10"], 120, "root")
    st.clock.shift(seconds=20)
    assert st.api.table().trial_left == 100


def test_preview_changes_nothing_and_takes_the_list_and_the_filter_asked(tmp_path):
    st, w = fw_stand(tmp_path, settings=off("192.0.2.10"))
    st.act_as(TERMINAL)
    plan = st.api.preview(["198.51.100.0/24", "10.8.1.50"], True)
    assert plan.filter is True and nets(plan.resolved.allow4) == nets(["198.51.100.0/24", "10.8.1.50"])
    assert nets(plan.resolved.tunnel4) == nets(["10.8.1.50"]) and nets(plan.admins) == nets([ADMIN])
    assert plan.table, "текста таблицы нет"
    assert w.scene.puts() == [] and w.scene.tries() == [], "предпросмотр тронул хост"
    assert st.api.filter().allow == ["192.0.2.10"] and st.api.filter().enabled is False


def test_preview_without_arguments_is_as_now(tmp_path):
    st, _ = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(TERMINAL)
    plan = st.api.preview()
    assert plan.filter is True and nets(plan.resolved.allow4) == nets(["192.0.2.10"])


def test_preview_refuses_an_entry_out_of_shape(tmp_path):
    from awgbot.proto.errors import ApiError
    st, _ = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(TERMINAL)
    with pytest.raises(ApiError) as e:
        st.api.preview(["not an address"], None)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "entry")


@pytest.mark.parametrize(("host", "want"), [(HostRivals(True, False), Rivals(True, False)),
                                            (HostRivals(False, None), Rivals(False, None))])
def test_rivals_are_read_from_the_host(tmp_path, host, want):
    st, w = fw_stand(tmp_path, settings=off())
    w.scene.rivals = host
    assert st.api.rivals() == want


def test_unknown_rivals_are_not_no_rivals(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    w.scene.refuse("host.fw_rivals")
    assert st.api.rivals() == Rivals(None, None), "отказ службы хоста стал «соперников нет» (или отказом чтения)"


def test_remarks_with_the_filter_off_are_only_the_filter_off(tmp_path):
    """Как в 4.2.0: фильтр выключен — одно замечание о нём, прочих замечаний модуля нет."""
    st, w = fw_stand(tmp_path, settings=off())
    w.scene.rivals = HostRivals(True, True)
    assert [r.code for r in st.remarks()] == ["filter_off"]


def test_remarks_name_both_rivals_in_rank_order(tmp_path):
    st, w = fw_stand(tmp_path, settings=on(), names=Names())
    w.scene.rivals = HostRivals(True, True)
    got = st.remarks()
    codes = [r.code for r in got]
    assert codes == ["open_empty", "rival_ufw", "rival_firewalld"], f"замечания не те или не по порядку: {codes}"
    assert [r.rank for r in got] == sorted(r.rank for r in got)
    ranks = {r.code: r.rank for r in got}
    st2, _ = fw_stand(tmp_path / "off", settings=off())
    assert st2.remarks()[0].rank < ranks["open_empty"], "«фильтр выключен» не первым среди замечаний модуля"


def test_no_remark_for_a_filter_on_with_a_resolved_list(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.api.sync()
    assert [r.code for r in st.remarks()] == []


def test_names_that_do_not_resolve_are_a_remark_with_the_filter_open_to_all(tmp_path):
    names = Names()
    names.silent.add("gone.example.org")
    st, w = fw_stand(tmp_path, settings=on("gone.example.org"), names=names)
    got = {r.code: r.rank for r in st.remarks()}
    assert "open_unresolved" in got, f"вход открыт всем по именам, что не разрешаются, — не замечено: {got}"


def test_open_to_all_by_silent_names_is_said_once_per_set_of_names(tmp_path):
    names = Names()
    names.silent.update({"gone.example.org", "lost.example.org"})
    st, w = fw_stand(tmp_path, settings=on("gone.example.org"), names=names)
    tick(st)
    tick(st)
    assert [e.fields["names"] for e in st.events.of(OPEN)] == [["gone.example.org"]], \
        "«вход открыт всем» сказано не один раз на состав имён"
    st.conf.change("app.firewall.ssh_allow", ["gone.example.org", "lost.example.org"])
    tick(st)
    assert [sorted(e.fields["names"]) for e in st.events.of(OPEN)][-1] == ["gone.example.org", "lost.example.org"]


def test_open_to_all_is_not_said_with_the_filter_off_or_a_resolved_list(tmp_path):
    names = Names({"home.example.org": ["198.51.100.5"]})
    names.silent.add("gone.example.org")
    st, _ = fw_stand(tmp_path / "a", settings=off("gone.example.org"), names=names)
    tick(st)
    st2, _ = fw_stand(tmp_path / "b", settings=on("home.example.org", "gone.example.org"), names=names)
    tick(st2)
    assert st.events.of(OPEN) == [] and st2.events.of(OPEN) == []


def test_the_nat_port_answers_from_the_accepted_table(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    st.api.sync()
    port = nat_port(st)
    assert port.covers(SUBNET) is True
    assert port.covers("10.77.0.0/24") is False


def test_the_nat_port_says_none_when_the_table_is_not_known(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    w.scene.refuse("fw.host_accepted", "failed", "read")
    assert nat_port(st).covers(SUBNET) is None, "незнание маскарада стало «маскарада нет»"


def test_the_filter_port_of_the_slots_refreshes_the_table_and_tells_the_filter(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    port = filter_port(st)
    port.refresh()
    assert w.scene.puts(), "«фильтр обновить» от слотов не поставил таблицу"
    assert port.enabled() is True


def test_after_actions_the_gateways_hear_at_once(tmp_path):
    """Соседи после действий: шлюзам список сразу (`slots.channel_touch`), «SMB в туннеле» — за фильтром."""
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.act_as(CHAT)
    st.api.allow_add(["198.51.100.7"])
    assert "channel_touch" in w.slots.ops(), "шлюзы не узнали о новом списке сразу"


def test_the_table_contract_has_no_reserve_reads():
    """Пересылки хвоста гостевой зоны нет: чтение, которому нечего читать, на проводе не стоит."""
    from awgbot.agent.firewall import api as firewall_api
    assert "relay" not in firewall_api.SERVED["server"]
    assert not hasattr(firewall_api.Table, "relay")
