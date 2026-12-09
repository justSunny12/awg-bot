"""Половина «вход» договора `firewall` на шлюзе: фильтр, список входа, вторые владельцы правил.

Цена ошибки: фильтр включён с пустым списком — снаружи на шлюз не войти никому; запись не по форме попала в
`firewall.env`, который исполняет sh, — юнит обвязки не поднимается; адрес IPv6 отвергнут, а SSH шлюза по IPv6
открыт всем (Г-23); при срыве перевыставления файл и фильтр расходятся молча.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import Reasserted
from awgbot.proto.errors import ApiError

from ._make import NEW_CHAINS, OLD_CHAINS, TERMINAL, Scene, fw, gw_ssh_stand, nets, table, walk


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


def test_the_filter_is_read_from_the_file(tmp_path):
    st, _, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 2222, "ssh_filter": True, "ssh_allow": ("192.0.2.10",)}))
    got = fw(st).filter()
    assert (got.enabled, got.allow, got.ssh_port) == (True, ["192.0.2.10"], 2222)
    assert fw(st).enabled() is True


def test_enable_with_an_empty_list_goes_since_the_lan_is_always_open(tmp_path):
    """На шлюзе локальная сеть, сервер и подсети других шлюзов открыты всегда — пустой список не запирает вход,
    отказа «нет адресов» нет (в отличие от сервера)."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False}))
    walk(st, scene)
    fw(st).enable()
    assert scene.file.get("ssh_filter") is True
    assert "ssh_filter" in scene.reasserted()


def test_enable_writes_the_file_then_reasserts_the_filter(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False,
                                                      "ssh_allow": ("192.0.2.10",)}))
    walk(st, scene)
    fw(st).enable()
    assert scene.file.get("ssh_filter") is True
    order = [op for op in scene.ops() if op in ("fw.gw_local_put", "gw.host.reassert")]
    assert order[:2] == ["fw.gw_local_put", "gw.host.reassert"] and "ssh_filter" in scene.reasserted(), \
        "фильтр включается не перевыставлением обвязки после записи файла"


def test_enable_on_the_old_plumbing_is_refused_by_its_code(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_allow": ("192.0.2.10",)}))
    walk(st, scene, OLD_CHAINS)
    with pytest.raises(ApiError) as e:
        fw(st).enable()
    assert _why(e) == ("failed", "old_plumbing")


def test_a_reassert_out_of_time_keeps_the_file_and_says_on(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False, "ssh_allow": ("192.0.2.10",)})
    scene.reasserts = [Reasserted(state="timeout")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    with pytest.raises(ApiError) as e:
        fw(st).enable()
    assert _why(e) == ("failed", "timeout") and e.value.data.get("on") is True
    assert scene.file.get("ssh_filter") is True, "файл откатили, хотя обвязка ещё дорабатывает"


@pytest.mark.parametrize("on", [False, True], ids=["disable", "enable"])
def test_a_filter_toggle_with_an_unknown_outcome_is_brought_to_the_setting_by_the_tick(tmp_path, on):
    """Исход перевыставления не узнан — настройка остаётся (намерение человека), а таблицу к ней сводит такт."""
    scene = Scene(file={"ssh_port": 22, "ssh_filter": not on, "ssh_allow": ("192.0.2.10",)})
    scene.reasserts = [Reasserted(state="timeout", why="unsure"), Reasserted(state="done")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    st.api.follow(scene.probe(table(chains=NEW_CHAINS, ssh_filter=not on)))      # до переключения таблица — по настройке
    scene.journal.clear()
    with pytest.raises(ApiError) as e:
        if on:
            fw(st).enable()
        else:
            fw(st).disable()
    assert _why(e) == ("failed", "timeout") and scene.file.get("ssh_filter") is on
    st.api.follow(scene.probe(table(chains=NEW_CHAINS, ssh_filter=not on)))
    assert scene.reasserted() == ["ssh_filter", "ssh_filter"], "такт не свёл таблицу к настройке фильтра"
    st.api.follow(scene.probe(table(chains=NEW_CHAINS, ssh_filter=on)))
    assert scene.reasserted() == ["ssh_filter", "ssh_filter"], "таблица сошлась, а такт перевыставляет"


def test_a_real_refusal_of_the_reassert_puts_the_setting_back(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False, "ssh_allow": ("192.0.2.10",)})
    scene.reasserts = [Reasserted(state="failed", why="nft", detail="DUMMY")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    with pytest.raises(ApiError):
        fw(st).enable()
    assert scene.file.get("ssh_filter") is not True, "обвязка фильтр не поставила, а файл говорит «включён»"


def test_enable_while_the_plumbing_is_applying_is_busy(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False, "ssh_allow": ("192.0.2.10",)})
    scene.reassert_refusal = ("busy", {"why": "applying"})
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    with pytest.raises(ApiError) as e:
        fw(st).enable()
    assert _why(e) == ("busy", "applying")


def test_disable_turns_the_filter_off(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": True,
                                                      "ssh_allow": ("192.0.2.10",)}))
    off = fw(st).disable()
    assert off.applied is True
    assert scene.file.get("ssh_filter") is False
    assert "ssh_filter" in scene.reasserted()


def test_a_real_refusal_of_the_reassert_on_enable_is_the_host_form(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": False, "ssh_allow": ("192.0.2.10",)})
    scene.reasserts = [Reasserted(state="failed", why="nft", detail="DUMMY")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    with pytest.raises(ApiError) as e:
        fw(st).enable()
    assert e.value.name == "unavailable"
    assert (e.value.data.get("via"), e.value.data.get("op"), e.value.data.get("code")) == \
        ("core", "link.gw_reassert", "failed")


def test_disable_refused_by_the_plumbing_puts_the_filter_back_and_refuses(tmp_path):
    """Как в 4.2.0 на шлюзе: таблица фильтрует по-прежнему — файл назад, иначе тумблер показал бы «выключен»."""
    scene = Scene(file={"ssh_port": 22, "ssh_filter": True, "ssh_allow": ("192.0.2.10",)})
    scene.reasserts = [Reasserted(state="failed", why="nft", detail="DUMMY")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        fw(st).disable()
    assert e.value.name == "unavailable" and e.value.data.get("op") == "link.gw_reassert"
    assert scene.file.get("ssh_filter") is True, "обвязка фильтр не сняла, а файл говорит «выключен»"


def test_disable_out_of_time_keeps_the_file_and_says_off(tmp_path):
    scene = Scene(file={"ssh_port": 22, "ssh_filter": True, "ssh_allow": ("192.0.2.10",)})
    scene.reasserts = [Reasserted(state="timeout")]
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        fw(st).disable()
    assert _why(e) == ("failed", "timeout") and e.value.data.get("on") is False
    assert scene.file.get("ssh_filter") is False, "файл откатили, хотя обвязка ещё дорабатывает"


def test_overlapping_entries_collapse_into_the_covering_net_within_a_family(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    added = fw(st).allow_add(["192.0.2.0/24", "192.0.2.5", "198.51.100.0/24", "198.51.100.0/25"])
    assert nets(added.entries) == nets(["192.0.2.0/24", "198.51.100.0/24"]), "пересекающиеся записи не схлопнуты"
    assert nets(scene.file.get("ssh_allow") or ()) == nets(["192.0.2.0/24", "198.51.100.0/24"])


@pytest.mark.parametrize("entry", ["2001:db8:5::7", "2001:db8::/32"])
def test_an_ipv6_entry_is_refused_and_writes_nothing(tmp_path, entry):
    """IPv6 к SSH не пускается никто — и на шлюзе."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    with pytest.raises(ApiError) as e:
        fw(st).allow_add([entry])
    assert (e.value.name, e.value.data.get("why"), e.value.data.get("shape")) == ("failed", "entry", "ipv6")
    assert not scene.file.get("ssh_allow"), "запись IPv6 попала в файл"


def test_a_names_entry_is_accepted(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    added = fw(st).allow_add(["home.example.org"])
    assert "home.example.org" in added.entries


@pytest.mark.parametrize("bad", ["a;reboot", "192.0.2.0/33", "$(id)"])
def test_an_entry_out_of_shape_is_refused_and_the_file_is_not_written(tmp_path, bad):
    """В `firewall.env` идут только проверенные значения: файл исполняет sh."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    with pytest.raises(ApiError) as e:
        fw(st).allow_add(["192.0.2.10", bad])
    assert _why(e) == ("failed", "entry") and e.value.data.get("entry") == bad and "shape" in e.value.data
    assert scene.local_puts() == [], "запись не по форме (или её соседка) дошла до firewall.env"


def test_remove_of_an_absent_entry_is_refused(tmp_path):
    st, _, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_allow": ("192.0.2.10",)}))
    with pytest.raises(ApiError) as e:
        fw(st).allow_remove(["198.51.100.1"])
    assert _why(e) == ("failed", "absent")


def test_the_last_address_under_the_filter_can_go_since_the_lan_is_always_open(tmp_path):
    """Отказа «последний адрес» на шлюзе нет: вход из локальной сети и с сервера остаётся при пустом списке."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": True,
                                                      "ssh_allow": ("192.0.2.10",)}))
    removed = fw(st).allow_remove(["192.0.2.10"])
    assert removed.allow == []
    assert tuple(scene.file.get("ssh_allow") or ()) == ()


def test_a_remove_from_the_terminal_goes_at_once_on_the_gateway(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": True,
                                                      "ssh_allow": ("192.0.2.10", "192.0.2.11")}))
    st.act_as(TERMINAL)
    removed = fw(st).allow_remove(["192.0.2.11"])
    assert removed.allow == ["192.0.2.10"]
    assert tuple(scene.file.get("ssh_allow") or ()) == ("192.0.2.10",)


def test_unknown_rivals_are_none_not_a_refusal(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path)
    scene.refuse("host.fw_rivals")
    got = fw(st).rivals()
    assert (got.ufw, got.firewalld) == (None, None), "«не узнать» стало «вторых владельцев нет» или отказом"


def test_a_removal_whose_sets_did_not_stand_answers_not_applied(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_allow": ("192.0.2.10", "198.51.100.7")}))
    scene.refuse("fw.gw_set_put")
    got = fw(st).allow_remove(["198.51.100.7"])
    assert (got.allow, got.applied) == (["192.0.2.10"], False), "набор не встал, а ответ — «применено»"
