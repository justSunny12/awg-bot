"""Замечание при запуске: служба nftables дистрибутива включена на автозагрузку.

Цена ошибки: при старте и обновлении пакета служба стирает все правила хоста — таблицу защиты вернёт свой юнит,
правила других программ не вернёт никто; обновление чужую службу не выключает, и без замечания администратор об
этом не узнает. Обратная ошибка — тревога о выключенной или не установленной службе, или на «не узнать».
"""
from __future__ import annotations

import pytest

from awgbot.agent.firewall.remarks import RANKS
from awgbot.core.unit.model import UnitState
from awgbot.core.host.model import Rivals as HostRivals

from ._make import Names, fw_stand, off, on


def _codes(tmp_path, state: UnitState, settings: dict[str, object] | None = None) -> list[str]:
    st, w = fw_stand(tmp_path, settings=settings or on("192.0.2.10"))
    st.api.sync()
    w.scene.nftables = state
    return [r.code for r in st.remarks()]


@pytest.mark.parametrize("file_state", ["enabled", "enabled-runtime", "static", "alias"])
def test_an_enabled_nftables_service_is_a_remark(tmp_path, file_state):
    state = UnitState("inactive", file_state, "success")                  # type: ignore[arg-type]
    assert _codes(tmp_path, state) == ["nftables_on"]


@pytest.mark.parametrize("state", [UnitState("active", "disabled", "success"),
                                   UnitState("inactive", "masked", "success"),
                                   UnitState("inactive", "not-found", ""),
                                   UnitState("", "", "")],
                         ids=["disabled", "masked", "not_installed", "unread"])
def test_a_disabled_absent_or_unread_nftables_service_is_no_remark(tmp_path, state):
    assert _codes(tmp_path, state) == []


def test_a_refused_read_is_no_remark(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.api.sync()
    w.scene.nftables = UnitState("active", "enabled", "success")
    w.scene.refuse("unit.state")
    assert [r.code for r in st.remarks()] == []


def test_the_service_asked_is_nftables(tmp_path):
    st, w = fw_stand(tmp_path, settings=on("192.0.2.10"))
    st.remarks()
    assert [args for op, args in w.scene.journal if op == "unit.state"] == [{"name": "nftables.service"}]


def test_the_remark_goes_after_the_rivals(tmp_path):
    st, w = fw_stand(tmp_path, settings=on(), names=Names())
    w.scene.rivals = HostRivals(True, True)
    w.scene.nftables = UnitState("active", "enabled", "success")
    got = st.remarks()
    assert [r.code for r in got][-3:] == ["rival_ufw", "rival_firewalld", "nftables_on"]
    assert [r.rank for r in got] == sorted(r.rank for r in got) and RANKS["nftables_on"] > RANKS["rival_firewalld"]


def test_with_the_filter_off_the_service_is_still_said(tmp_path):
    """Служба стирает и постоянное правило входа из туннеля, и таблицу целиком — это не второй владелец правил."""
    st, w = fw_stand(tmp_path, settings=off())
    w.scene.nftables = UnitState("active", "enabled", "success")
    w.scene.rivals = HostRivals(True, True)
    assert [r.code for r in st.remarks()] == ["filter_off", "nftables_on"]
    w.scene.nftables = UnitState("inactive", "disabled", "success")
    assert [r.code for r in st.remarks()] == ["filter_off"]
