"""Месяц счёта линка — календарный в поясе показа установки, как у счёта трафика пользователей.

Цена ошибки: на шлюзе восточнее пояса хранения первые часы месяца уходят в счёт прошлого, а цифры копии с сервера
нового месяца не переносятся (`month_merge` сверяет другой «сейчас»).
"""
from __future__ import annotations

from datetime import datetime

import pytest

from awgbot.agent.kernel.clock import STORE_TZ
from tests5.kit import FakeClock

from ._make import Scene, host_stand, make_probe

# 30.11 22:30 в поясе хранения — уже 1.12 в поясе UTC+5
EDGE = datetime(2026, 11, 30, 22, 30, tzinfo=STORE_TZ)


def _east(tmp_path, monkeypatch: pytest.MonkeyPatch, zone: str = "UTC+5"):
    scene = Scene(clock=FakeClock(EDGE))
    st, _ = host_stand(tmp_path, scene)
    monkeypatch.setattr(st.conf, "tz", lambda: zone)
    return st, scene


def test_the_month_of_the_count_is_the_month_of_the_display_zone(tmp_path, monkeypatch):
    st, _ = _east(tmp_path, monkeypatch)
    link = st.api.observed(make_probe(st.clock, rx=100, tx=200))
    assert link.month == "2026-12", link.month
    assert st.api.link().month == "2026-12"


def test_server_figures_of_the_display_month_are_merged(tmp_path, monkeypatch):
    st, _ = _east(tmp_path, monkeypatch)
    assert st.api.month_merge("2026-12", 10, 20) is True
    assert st.api.month_merge("2026-11", 10, 20) is False


def test_an_unparsable_zone_falls_back_to_the_store_zone(tmp_path, monkeypatch):
    st, _ = _east(tmp_path, monkeypatch, zone="DUMMY/Nowhere")
    assert st.api.observed(make_probe(st.clock)).month == "2026-11"
