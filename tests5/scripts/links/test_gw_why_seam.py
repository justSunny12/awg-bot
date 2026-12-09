"""Стык «обвязка шлюза → служба хоста → агент»: настоящий `routing-gw-setup.sh` (и помощник своих списков
из его heredoc) под подставными программами, его вывод разбирает тот же разбор, что у службы хоста
(`core/link/_script.outcome` операции `gw_uplink_begin`, `core/lan/result.domain_ran`), исход отдаётся
модулю агента стендом его сборки.

Порознь обе половины проверены и без этого: подставные скрипты служб печатают коды сами, а модули агента
получают готовый `Ran`. Цена ошибки: скрипт отказал до установки аплинка, а код причины не дошёл — агент
считает, что новый конфиг стоял и не поднялся, откатывает то, чего не ставили, и говорит «вернул прежний»
вместо «не применён»; занятые списки выглядят поломкой записи, а не «занято, повтори».
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.core.lan import result as lan_result
from awgbot.core.link import _script
from awgbot.core.link._res import GW_SCRIPT
from awgbot.core.link.gw import _BEGIN_HOWS
from awgbot.core.os.host import Done
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX
from tests5.gw.cfg._docs import DEAD, MOVED_UPLINK, document
from tests5.gw.cfg._make import UP_FAILED, Rig
from tests5.gw.host._make import UPLINK_TEXT, Scene, host_stand, uplink_conf
from tests5.gw.own._make import Scene as OwnScene
from tests5.gw.own._make import own_stand
from tests5.kit import shkit
from tests5.kit.shcases.gw import HOST, UIN, UNIT_ENV, UP
from tests5.kit.shcases.gw import uplink_conf as script_uplink
from tests5.kit.shcases.lan import DOM, LISTS
from tests5.kit.shkit import Case, rule, run_case

pytestmark = pytest.mark.unit

PRIOR = script_uplink()                       # стоящий конфиг аплинка
NAMED = {**UNIT_ENV, "UPLINK_IF": "awg0"}


def _done(snap: dict[str, Any]) -> Done:
    return Done(snap["rc"], "\n".join(snap["stdout"]), "\n".join(snap["stderr"]))


def _refusing(monkeypatch: pytest.MonkeyPatch, prog: str, needle: str) -> None:
    """Утилита прогона `prog` отказывает на вызове, в строке которого есть `needle`; прочие — настоящей."""
    tools = shkit.Run.tools

    def patched(self: shkit.Run, absent: tuple[str, ...]) -> None:
        tools(self, absent)
        link = self.util / prog
        real = os.path.realpath(link)
        link.unlink()                                    # ссылка на системную программу — не писать сквозь неё
        link.write_text(f'#!/bin/sh\ncase "$*" in *"{needle}"*) echo DUMMY >&2; exit 1 ;; esac\n'
                        f'exec "{real}" "$@"\n', encoding="utf-8")
        link.chmod(0o755)

    monkeypatch.setattr(shkit.Run, "tools", patched)


def _uplink(tmp_path: Path, *, env: dict[str, str] = NAMED, table: bool = True, rules: tuple[dict, ...] = ()):
    case = Case("routing-gw-setup.sh", "seam", ("--uplink", UIN), env=env,
                seed={UIN: script_uplink("b", table=table), UP: (PRIOR, 0o600)}, links=("awg0",),
                rules=(*rules, *HOST))
    snap = run_case(case, tmp_path / "sh")
    ran = _script.outcome(_done(snap), "uplink", _BEGIN_HOWS, where=GW_SCRIPT)
    on_disk = (Path(os.path.realpath(tmp_path / "sh")) / "fs" / UP.lstrip("/")).read_text(encoding="utf-8")
    return ran, snap, on_disk


def _agent(tmp_path: Path, ran: Any) -> tuple[Any, Scene]:
    scene = Scene()
    scene.begins.append(ran)
    st, _ = host_stand(tmp_path / "host", scene)
    return st.api.uplink_put(uplink_conf()), scene


def _said(tmp_path: Path, put: Any) -> list[tuple[str, object]]:
    """Аварийная попытка аплинка модулем настроек шлюза с исходом `put` — выпущенные им отказы."""
    rig = Rig(tmp_path / "cfg")
    ack = rig.send(document(gen=9, uplink=MOVED_UPLINK))
    assert ack is not None and "uplink" in ack.wait, ack
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.scene.up_put = put
    rig.tick(seconds=UPLINK_DEAD_S)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 1
    return [(e.variant, e.fields.get("reason")) for e in rig.events.of(UP_FAILED)]


def test_an_uplink_without_table_off_is_refused_before_install_up_to_the_agent_event(tmp_path):
    ran, snap, on_disk = _uplink(tmp_path, table=False)
    assert (ran.end, ran.why) == ("refused", "uplink_no_table_off"), snap
    assert on_disk == PRIOR
    put, scene = _agent(tmp_path, ran)
    assert (put.state, put.why) == ("refused", "uplink_no_table_off")
    assert scene.uplink == UPLINK_TEXT


# Настоящий хвост вывода обвязки длиннее предела поля события `os` (`OS_TEXT_MAX`): событие примет каталог,
# только если модуль настроек шлюза режет его пределом события, а не пределом отказа. Подставной хвост
# короткий, поэтому без настоящего скрипта этого не видно.
def test_an_uplink_refused_before_install_is_told_as_refused_with_its_code(tmp_path):
    ran, _, _ = _uplink(tmp_path, table=False)
    put, _ = _agent(tmp_path, ran)
    assert len(put.detail) > OS_TEXT_MAX, "хвост вывода короче предела события — проверять нечего"
    assert _said(tmp_path, put) == [("refused", "uplink_no_table_off")]


@pytest.mark.parametrize("why", ["uplink_backup", "uplink_write", "uplink_unnamed"])
def test_a_refusal_before_install_keeps_the_prior_config_and_is_refused_by_the_agent(tmp_path, monkeypatch, why):
    env = NAMED
    if why == "uplink_backup":
        _refusing(monkeypatch, "cp", ".conf.before")
    elif why == "uplink_write":
        _refusing(monkeypatch, "install", "uplink.render")
    else:
        env = UNIT_ENV
    ran, snap, on_disk = _uplink(tmp_path, env=env)
    assert (ran.end, ran.why) == ("refused", why), snap
    assert on_disk == PRIOR, "прежний конфиг аплинка не тот байт в байт"
    put, scene = _agent(tmp_path, ran)
    assert (put.state, put.why) == ("refused", why)
    assert scene.uplink == UPLINK_TEXT


def test_a_new_uplink_that_did_not_come_up_and_was_reverted_by_the_script_is_reverted(tmp_path):
    ran, snap, on_disk = _uplink(tmp_path, rules=(rule("systemctl start awg-quick@awg0", rc=1, times=1),))
    assert (ran.end, ran.why) == ("refused", "uplink_down_reverted"), snap
    assert on_disk == PRIOR
    put, _ = _agent(tmp_path, ran)
    assert (put.state, put.why) == ("reverted", "uplink_down_reverted")
    assert [v for v, _ in _said(tmp_path, put)] == ["reverted"]


def test_own_lists_held_by_another_run_reach_the_agent_as_busy_job(tmp_path):
    case = Case(DOM[0], "seam", ("add", "a.example.org"), helper=DOM[1], seed=LISTS,
                rules=(rule("flock -w 60 9", rc=1),))
    snap = run_case(case, tmp_path / "sh")
    assert snap["rc"] == 75, snap
    ran = lan_result.domain_ran(_done(snap), lan_result.SAME_LISTS, where="awg-lan-domain.sh", edit=True)
    assert (ran.end, ran.why) == ("refused", "lists_busy"), snap
    scene = OwnScene()
    scene.ends["landomain"] = (ran.end, ran.why)
    st, scene, _ = own_stand(tmp_path / "own", scene)
    with pytest.raises(ApiError) as e:
        st.api.edit("add", ("a.example.org",))
    assert (e.value.name, e.value.data.get("why")) == ("busy", "job")
