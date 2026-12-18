"""Строка SSH-доступа панели шлюза по виду обвязки: каждому виду из договора `gw.sshaccess` — свои слова.

Цена ошибки: обвязку сняли, а панель говорит «обвязка старого образца» — человек ищет старую обвязку, которой нет,
вместо того чтобы восстановить снятую.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.gw.sshaccess.model import PlumbingKind
from awgbot.render.panel import gateway as panel


def _line(kind: str, *, flt: bool = False, allow: int = 0) -> str:
    return panel.ssh_line(panel.Ssh(port=22, owner="none", sshd_down=False, plumbing=kind, filter=flt, allow=allow))


def test_each_plumbing_kind_has_its_own_words():
    got = {k: _line(k) for k in get_args(PlumbingKind)}
    assert set(panel.NO_CHAIN) == set(get_args(PlumbingKind)) - {"new"}, "не у каждого вида без цепочки свои слова"
    for kind, why in panel.NO_CHAIN.items():
        assert got[kind] == f"{got['new']} ({why})"
    assert all(why not in got["new"] for why in panel.NO_CHAIN.values())
    assert len(set(got.values())) == len(got)


@pytest.mark.parametrize("kind", ["old", "none"])
def test_without_the_filter_chain_the_saved_filter_is_not_shown_as_on(kind):
    """Фильтр в настройке включён, а цепочки нет — снаружи он не действует: «фильтр: …» не пишется."""
    assert _line(kind, flt=True, allow=2) == _line(kind)
    assert _line(kind, flt=True, allow=2) != _line("new", flt=True, allow=2)
