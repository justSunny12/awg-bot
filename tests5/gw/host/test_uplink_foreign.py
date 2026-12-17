"""Чужой туннель не трогаем: интерфейс, найденный одной догадкой «единственный туннель AWG, кроме линка», транзакция
аплинка берёт, только если он свой — ключ устройства его конфига назван документом (новый или прежний ключ) или
юнитом обвязки (ключи признания). Аплинк, названный настройкой, итогом скрипта или ведущий к тому же серверу, что
линк, — свой без сверки ключей.

Цена ошибки: туннель, поставленный на шлюзе руками (или другим писателем конфигов), молча перезаписывается конфигом
аплинка с сервера — прежний конфиг пропадает бесследно (копию служба хоста снимает при удаче); «не прочитан»,
принятое за «чужой», — окончательный отказ своему аплинку там, где сервер повторил бы.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.gw.host.model import APPLYING, UPLINK_INTERFACE
from awgbot.agent.gw.host.txn.uplink import FRESH_IF
from tests5.kit import refused

from ._make import (NEW_PUB, UPLINK_IF, UPLINK_PREV, UPLINK_PUB, UPLINK_TEXT, Scene, host_stand, key, refusal,
                    uplink_conf)

ELSEWHERE = "198.51.100.200"            # вторая сторона туннеля — не сервер линка
FOREIGN_PUB = key(0xF0)                 # ключ устройства постороннего туннеля
OLD_DOC_PUB = key(0x5A)                 # прежний ключ, названный документом


def _only(pub: str = FOREIGN_PUB, **kw: object) -> Scene:
    """Итог скрипта аплинка не называет, единственный туннель кроме линка ведёт не к серверу линка."""
    scene = Scene(uplink_live=ELSEWHERE, **kw)  # type: ignore[arg-type]
    scene.state = replace(scene.state, uplink_if=None)
    scene.pubs[UPLINK_IF] = pub
    return scene


def _untouched(st, scene: Scene) -> None:
    assert scene.writes() == [], f"чужой туннель тронут: {scene.writes()}"
    assert scene.uplink == UPLINK_TEXT
    assert st.api.uplink_recover() is None, "журнал транзакции записан"


def _busy(e) -> None:
    assert (e.name, e.data.get("why")) == ("busy", APPLYING), (e.name, e.data)


@pytest.mark.parametrize("fresh", [False, True])
def test_a_lone_foreign_tunnel_is_refused_and_left_as_it_was(tmp_path, fresh):
    scene = _only()
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf(), fresh=fresh)
    assert (got.state, got.why) == ("refused", "uplink_foreign")
    _untouched(st, scene)
    assert "link.gw_uplink_begin" not in scene.ops()


@pytest.mark.parametrize("pub", [NEW_PUB, OLD_DOC_PUB], ids=["new", "prev"])
def test_a_lone_tunnel_with_a_key_named_by_the_document_is_ours(tmp_path, pub):
    scene = _only(pub)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf(prev=OLD_DOC_PUB))
    assert got.state == "applied"
    assert scene.calls("link.gw_uplink_begin")[0]["uplink_if"] == UPLINK_IF


@pytest.mark.parametrize("pub, prev", [(UPLINK_PUB, None), (UPLINK_PREV, UPLINK_PREV)], ids=["key", "prev_key"])
def test_a_lone_tunnel_with_a_recognition_key_of_the_unit_is_ours(tmp_path, pub, prev):
    scene = _only(pub)
    scene.env = replace(scene.env, gateway_prev_pubkey=prev)
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf(prev=""))
    assert got.state == "applied"


def test_a_tunnel_to_the_server_of_the_link_is_ours_without_keys(tmp_path):
    scene = Scene()
    scene.state = replace(scene.state, uplink_if=None)
    scene.pubs[UPLINK_IF] = FOREIGN_PUB
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "applied"
    assert "iface.params" not in scene.ops(), "ключ сверялся у аплинка, найденного по серверу"


def test_an_uplink_named_by_the_script_is_ours_without_keys(tmp_path):
    scene = Scene(uplink_live=ELSEWHERE)
    scene.pubs[UPLINK_IF] = FOREIGN_PUB
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "applied"


def test_an_uplink_named_by_the_setting_is_ours_without_keys(tmp_path):
    st, scene = host_stand(tmp_path, _only(), settings={UPLINK_INTERFACE.key: UPLINK_IF})
    assert st.api.uplink_put(uplink_conf()).state == "applied"


@pytest.mark.parametrize("code, why", [("busy", ""), ("unavailable", "connect"), ("timeout", ""),
                                       ("failed", "read")])
def test_an_unread_key_is_busy_not_foreign(tmp_path, code, why):
    scene = _only()
    scene.fail("iface.params", refusal("iface.params", code, why))
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.uplink_put, uplink_conf()))
    _untouched(st, scene)


def test_an_unread_unit_is_busy_not_foreign(tmp_path):
    scene = _only()
    st, _ = host_stand(tmp_path, scene)
    scene.fail("link.gw_env", times=2)     # первое чтение — имя линка для поиска аплинка, второе — ключи юнита
    _busy(refused(st.api.uplink_put, uplink_conf()))
    _untouched(st, scene)


@pytest.mark.parametrize("code, why", [("invalid", "iface"), ("failed", "no_private_key")])
def test_a_tunnel_without_a_conf_or_its_key_is_foreign(tmp_path, code, why):
    """Конфига в каталоге AWG нет или в нём нет закрытого ключа: свой аплинк всегда стоит конфигом с ключом."""
    scene = _only()
    scene.fail("iface.params", refusal("iface.params", code, why))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.why) == ("refused", "uplink_foreign")
    _untouched(st, scene)


# ── имя первого аплинка ──────────────────────────────────────────────────────

def _first(others: tuple[str, ...] = ()) -> Scene:
    """Шлюз, подключённый командой: аплинка нет, итог скрипта его не называет; `others` — прочие живые туннели."""
    scene = Scene()
    scene.uplink = None
    scene.others.extend(others)
    return scene


def test_the_first_uplink_goes_on_the_free_default_name(tmp_path):
    scene = _first()
    st, _ = host_stand(tmp_path, scene)
    st.api.uplink_put(uplink_conf(), fresh=True)
    assert scene.calls("link.gw_uplink_begin")[0]["uplink_if"] == FRESH_IF


def test_the_first_uplink_does_not_replace_a_live_foreign_tunnel_of_the_default_name(tmp_path):
    """Два посторонних туннеля — догадка пуста; один из них носит имя по умолчанию, конфига в каталоге AWG нет."""
    scene = _first((FRESH_IF, "awgx"))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf(), fresh=True)
    assert (got.state, got.why) == ("refused", "uplink_foreign")
    _untouched_first(st, scene)


def test_the_first_uplink_does_not_replace_a_foreign_conf_of_the_default_name(tmp_path):
    scene = _first((FRESH_IF, "awgx"))
    scene.pubs[FRESH_IF] = FOREIGN_PUB
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf(), fresh=True).why == "uplink_foreign"
    _untouched_first(st, scene)


def test_the_first_uplink_takes_the_default_name_that_is_its_own(tmp_path):
    scene = _first((FRESH_IF, "awgx"))
    scene.pubs[FRESH_IF] = NEW_PUB
    st, _ = host_stand(tmp_path, scene)
    st.api.uplink_put(uplink_conf(), fresh=True)
    assert scene.calls("link.gw_uplink_begin")[0]["uplink_if"] == FRESH_IF


@pytest.mark.parametrize("fresh", [False, True])
def test_unread_interfaces_are_busy_not_absent(tmp_path, fresh):
    scene = _first() if fresh else Scene()
    scene.state = replace(scene.state, uplink_if=None)
    scene.fail("iface.names")
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.uplink_put, uplink_conf(), fresh=fresh))
    assert scene.writes() == []


def test_an_unread_kernel_while_the_default_name_is_checked_is_busy(tmp_path):
    """Конфига с именем по умолчанию нет, а живой ли интерфейс с этим именем — не прочитано: занято, не «свободно»."""
    scene = _first()
    scene.on("iface.params", lambda **_: scene.fail("iface.names"))
    st, _ = host_stand(tmp_path, scene)
    _busy(refused(st.api.uplink_put, uplink_conf(), fresh=True))
    assert scene.writes() == []


def _untouched_first(st, scene: Scene) -> None:
    assert scene.writes() == [], f"чужой туннель тронут: {scene.writes()}"
    assert st.api.uplink_recover() is None, "журнал транзакции записан"

