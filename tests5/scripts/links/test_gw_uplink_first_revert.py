"""Откат первого аплинка: прежнего конфига не было — откат снимает сам аплинк.

На чистом устройстве первый аплинк привозит документ конфигурации: `--uplink` ставит конфиг и поднимает
`awg-quick@<аплинк>`, проба агента рукопожатия не видит и зовёт `--uplink-revert`. Копии прежнего нет — раньше
ответ был «uplink: unchanged», агент читал его удачным откатом, а аплинк оставался поднятым и в автозагрузке с
мёртвым пиром: его строки политики уводили Telegram и GitHub самого шлюза в туннель, который не отвечает, — шлюз
терял связь с ботом и не мог скачать даже повтор команды подключения.

Цена ошибки в другую сторону: откат после `--uplink-commit` или при стоявшем прежде конфиге, снявший аплинк, —
шлюз без связи после удачной смены.

Настоящий `routing-gw-setup.sh` под подставными программами (`tests5/kit/shkit.py`); состояние после первого
прогона переносится во второй файлами с диска.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests5.kit.shcases.gw import HOST, UIN, UNIT_ENV, UP, uplink_conf
from tests5.kit.shkit import Case, rule, run_case

pytestmark = pytest.mark.unit

S = "routing-gw-setup.sh"
ENV = {**UNIT_ENV, "UPLINK_IF": "awg0"}
FIRST = f"{UP}.first"
BEFORE = f"{UP}.before"
UNIT = "awg-quick@awg0"


def _root(tmp: Path) -> Path:
    return Path(os.path.realpath(tmp)) / "fs"


def _cmds(snap: dict) -> list[str]:
    return [c["cmd"] for c in snap["calls"]]


def _carry(tmp: Path, *paths: str) -> dict:
    """Файлы, которые прогон оставил на диске, — исходными файлами следующего прогона (с режимом)."""
    out = {}
    for p in paths:
        f = _root(tmp) / p.lstrip("/")
        if f.exists():
            out[p] = (f.read_text("utf-8"), f.stat().st_mode & 0o777)
    return out


def _revert(tmp: Path, seed: dict, links=("awg0",)) -> dict:
    snap = run_case(Case(S, "first-revert", ("--uplink-revert",), env={"UPLINK_IF": "awg0"}, seed=seed,
                         links=links), tmp)
    assert snap["rc"] == 0, snap["stdout"] + snap["stderr"]
    return snap


def _uplink(tmp: Path, seed: dict | None = None, rules=()) -> dict:
    return run_case(Case(S, "first", ("--uplink", UIN), env=ENV, seed={UIN: uplink_conf("b"), **(seed or {})},
                         links=("awg0",), rules=(*rules, *HOST)), tmp)


def _assert_taken_down(snap: dict, tmp: Path) -> None:
    assert "uplink: reverted" in snap["stdout"], snap["stdout"]
    assert f"systemctl disable --now {UNIT}" in _cmds(snap), \
        f"аплинк остался в автозагрузке и поднятым: {_cmds(snap)}"
    left = [p for p in (UP, FIRST, BEFORE) if (_root(tmp) / p.lstrip("/")).exists()]
    assert left == [], f"после отката первого аплинка остались файлы: {left}"


def test_the_first_uplink_installs_a_mark_that_there_was_none_before(tmp_path):
    snap = _uplink(tmp_path / "up")
    assert snap["rc"] == 0 and "uplink: installed" in snap["stdout"], snap["stdout"] + snap["stderr"]
    assert (_root(tmp_path / "up") / FIRST.lstrip("/")).is_file(), "нет отметки «прежнего не было»"
    assert not (_root(tmp_path / "up") / BEFORE.lstrip("/")).exists()


def test_reverting_the_first_uplink_stops_disables_and_removes_it(tmp_path):
    _uplink(tmp_path / "up")
    seed = _carry(tmp_path / "up", UP, FIRST)
    assert set(seed) == {UP, FIRST}, seed.keys()
    snap = _revert(tmp_path / "rev", seed)
    _assert_taken_down(snap, tmp_path / "rev")
    assert "awg-quick down awg0" in _cmds(snap), _cmds(snap)
    assert not [c for c in _cmds(snap) if c.startswith(("systemctl start", "systemctl enable"))], \
        f"откат первого аплинка его поднимает: {_cmds(snap)}"


def test_the_first_uplink_that_did_not_come_up_is_taken_down_by_the_revert_too(tmp_path):
    """`systemctl start` отказал: прежнего конфига нет — назад ставить нечего, новый лежит на диске. Откат агента
    снимает его так же, а не отвечает «нечего возвращать»."""
    up = _uplink(tmp_path / "up", rules=(rule(f"systemctl start {UNIT}", rc=1),))
    assert up["rc"] == 1 and "uplink: installed" not in up["stdout"], up["stdout"] + up["stderr"]
    seed = _carry(tmp_path / "up", UP, FIRST)
    assert FIRST in seed, f"отказ подъёма первого аплинка не оставил отметки — откату нечем его снять: {seed.keys()}"
    _assert_taken_down(_revert(tmp_path / "rev", seed, links=()), tmp_path / "rev")


def test_after_the_commit_the_revert_takes_nothing_down(tmp_path):
    up = run_case(Case(S, "first", ("--uplink-commit",), env=ENV, seed={UIN: uplink_conf("b")}, links=("awg0",),
                       rules=HOST, pre=(("--uplink", UIN),)), tmp_path / "up")
    assert up["rc"] == 0 and "uplink: committed" in up["stdout"], up["stdout"] + up["stderr"]
    seed = _carry(tmp_path / "up", UP, FIRST, BEFORE)
    assert set(seed) == {UP}, f"итог пробы оставил следы транзакции: {seed.keys()}"
    snap = _revert(tmp_path / "rev", seed)
    assert "uplink: unchanged" in snap["stdout"], snap["stdout"]
    assert not [c for c in _cmds(snap) if c.startswith(("systemctl", "awg-quick"))], \
        f"откат после подтверждения тронул аплинк: {_cmds(snap)}"
    assert (_root(tmp_path / "rev") / UP.lstrip("/")).read_text("utf-8") == seed[UP][0], "конфиг аплинка тронут"


def test_with_a_standing_uplink_the_revert_puts_the_previous_back_as_before(tmp_path):
    """Аплинк стоял: копия прежнего, отметки нет; откат ставит прежний байт в байт и поднимает его, не выключая."""
    old = uplink_conf()
    _uplink(tmp_path / "up", seed={UP: (old, 0o600)})
    seed = _carry(tmp_path / "up", UP, FIRST, BEFORE)
    assert set(seed) == {UP, BEFORE}, f"при стоявшем аплинке появилась отметка «прежнего не было»: {seed.keys()}"
    snap = _revert(tmp_path / "rev", seed)
    assert "uplink: reverted" in snap["stdout"], snap["stdout"]
    assert (_root(tmp_path / "rev") / UP.lstrip("/")).read_text("utf-8") == old, "прежний конфиг не вернулся"
    assert f"systemctl start {UNIT}" in _cmds(snap), _cmds(snap)
    assert not [c for c in _cmds(snap) if c.startswith("systemctl disable")], \
        f"откат при стоявшем аплинке снял его с автозагрузки: {_cmds(snap)}"

