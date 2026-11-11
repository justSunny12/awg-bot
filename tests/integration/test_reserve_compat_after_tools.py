"""Пара после смены выпуска и откат занятого сервера — то, что читает базу:
инструменты терминала `tools/rsvafter.py` и `tools/rsvbusy.py` (действие
«откат», вид причины `--kind`), сервис `reserve_after_version` и строка
диалога «⬆️ Обновить до vX?».

Цена ошибки: инструмент, упавший на базе без пары или на старой базе, —
трассировка посреди обновления сервера, у которого резерва нет; `rollback`,
не узнавший вид причины, — второе подтверждение говорит не о том, что
сломается; диалог без строки — администратор обновляет один сервер пары и
остаётся без резерва, не зная об этом.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.bot.texts import fleet as ft
from awgbot.common import config
from awgbot.common.compat import COMPAT_FLOOR
from awgbot.infra.db import Database
from tests.integration import _reserve_common as rc
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.integration

BOTH = ("Пара с сервером «Beta» останется, но резерв работать не будет: выпуски серверов окажутся "
        "несовместимы (здесь v5.0.0, там v4.2.0). Заработает, когда «Beta» обновится до v5.0.0")


@pytest.fixture()
def paired(services, tmp_path, monkeypatch):
    """Сервер 4.2.0 в паре; второй сервер назвал выпуск 4.2.0 и ту же линию, что у этого."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)          # bot.db временной базы лежит здесь же
    monkeypatch.setattr(config, "INSTALLED_VERSION", "4.2.0")
    rc.pair_row(services)
    services.rsv_put("rsv_peer_state", {"version": "4.2.0", "name": "Beta", "floor": COMPAT_FLOOR})
    return services


def _tool(mod, capsys, *args) -> tuple[int, str, str]:
    code = mod.main(list(args))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


# ── tools/rsvafter.py ───────────────────────────────────────────────────────

def test_the_tool_says_the_same_words_in_one_line(paired, capsys):
    from tools import rsvafter
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0") == (0, BOTH + "\n", "")


def test_the_tool_is_silent_when_the_action_changes_nothing(paired, capsys):
    from tools import rsvafter
    assert _tool(rsvafter, capsys, "4.2.0.1", COMPAT_FLOOR) == (0, "", "")
    paired.rsv_put("rsv_peer_state", {"version": "5.0.0", "name": "Beta", "floor": "5.0.0"})
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0") == (0, "", ""), "догоняю второй сервер — предупреждать не о чем"


def test_the_tool_names_the_other_server_by_the_pair_row(paired, capsys):
    """Имя — из строки пары (его правит администратор), а не из давнего `st`."""
    from tools import rsvafter
    paired.db.reserve_peer_update(name="Gamma")
    code, out, _err = _tool(rsvafter, capsys, "5.0.0", "5.0.0")
    assert code == 0 and "«Gamma»" in out and "Beta" not in out, out


def test_without_a_pair_or_its_state_the_tool_is_silent(services, tmp_path, monkeypatch, capsys):
    from tools import rsvafter
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0") == (0, "", ""), "пары нет"
    rc.pair_row(services)
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0") == (0, "", ""), "второй сервер ещё не назвал выпуск"
    assert _tool(rsvafter, capsys) == (0, "", ""), "без аргументов"


@pytest.mark.parametrize("broken", ["reserve_peer", "get_state"])
def test_an_old_or_unreadable_base_does_not_break_the_action(paired, monkeypatch, capsys, broken):
    from tools import rsvafter

    def old(*_a, **_k):
        raise RuntimeError("no such table: reserve_peer")
    monkeypatch.setattr(Database, broken, old)
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0") == (0, "", "")


def test_without_a_base_the_tool_is_silent(tmp_path, monkeypatch, capsys):
    from tools import rsvafter
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "nowhere" / "deeper")
    assert _tool(rsvafter, capsys, "5.0.0", "5.0.0") == (0, "", "")


# ── tools/rsvbusy.py: откат ─────────────────────────────────────────────────

@pytest.mark.parametrize("key, state, kind, why", [
    ("rsv_out", "away", "away", "пользователи этого сервера сейчас у резерва «Beta» (away) — сначала их возврат"),
    ("rsv_in", "serving", "guest", "здесь сейчас пользователи и бот «Beta» (serving) — сначала их возврат к нему"),
])
def test_the_guard_names_the_kind_of_the_reason_on_request(paired, capsys, key, state, kind, why):
    from tools import rsvbusy
    paired.rsv_update(key, state=state)
    assert _tool(rsvbusy, capsys, "откат", "--kind") == (3, f"{kind}\n{why}\n", "")
    assert _tool(rsvbusy, capsys, "откат") == (3, f"{why}\n", ""), "без --kind — одна строка, как у update и restore"


def test_the_guard_speaks_of_the_rollback_while_waiting(paired, monkeypatch, capsys):
    """Ожидание правок: отказ и подсказка обхода — про откат, а не про обновление."""
    from tools import rsvbusy
    paired.rsv_update("rsv_out", await_merge=True)
    monkeypatch.delenv("AWG_RESERVE_IGNORE_WAIT", raising=False)
    code, out, _err = _tool(rsvbusy, capsys, "откат", "--kind")
    kind, _, why = out.partition("\n")
    assert code == 3 and kind == "wait", out
    assert "откат станет возможным" in why and "; откатить немедленно — AWG_RESERVE_IGNORE_WAIT=1 перед командой" in why, why
    monkeypatch.setenv("AWG_RESERVE_IGNORE_WAIT", "1")
    code, out, err = _tool(rsvbusy, capsys, "откат", "--kind")
    assert (code, out) == (0, "") and "ожидание снято по AWG_RESERVE_IGNORE_WAIT=1" in err


def test_a_free_server_is_free_for_the_rollback(paired, capsys):
    from tools import rsvbusy
    assert _tool(rsvbusy, capsys, "откат", "--kind") == (0, "", "")


# ── сервис и диалог ─────────────────────────────────────────────────────────

def test_the_service_answers_by_the_installed_version_and_the_pair(paired):
    shift = paired.reserve_after_version("v5.0.0", "5.0.0")
    assert (shift["out"], shift["in"], shift["line"], shift["name"]) == (True, True, True, "Beta")
    assert paired.reserve_after_version("v5.0.0", "")["line"] is False, "линия цели неизвестна — только по номеру"
    assert paired.reserve_after_version("4.2.0", COMPAT_FLOOR) == {}


def test_the_service_without_a_pair_says_nothing(services, monkeypatch):
    monkeypatch.setattr(config, "INSTALLED_VERSION", "4.2.0")
    assert services.reserve_after_version("5.0.0", "5.0.0") == {}


def _with_floor(release, floor: str):
    return dataclasses.replace(release, meta={**release.meta, "compat_floor": floor})


def _dialog(fleet, target_release) -> str:
    fleet.mp.setattr(config, "INSTALLED_VERSION", "4.2.0")
    fleet.releases(rel("v4.2.0", both=True), target_release)
    target = fleet.s.fleet_target()
    assert target is not None and target.tag == target_release.tag
    return ft.fleet_confirm(fleet.s.fleet_plan(target))


def _pair(fleet, name: str = "Beta", version: str = "4.2.0", floor: str = COMPAT_FLOOR) -> None:
    rc.pair_row(fleet.s)
    fleet.s.db.reserve_peer_update(name=name)
    fleet.s.rsv_put("rsv_peer_state", {"version": version, "name": name, "floor": floor})


def test_the_dialog_warns_when_the_target_takes_the_server_to_another_line(fleet):
    _pair(fleet)
    text = _dialog(fleet, _with_floor(rel("v5.0.0", both=True), "5.0.0"))
    assert text.startswith("⬆️ Обновить до v5.0.0?\n")
    assert text.endswith("\n\n⚠️ " + BOTH), text


def test_the_dialog_without_the_line_in_the_metadata_warns_by_the_version_only(fleet):
    """Метаданные выпуска до появления поля: линия цели неизвестна — одно направление."""
    _pair(fleet)
    text = _dialog(fleet, rel("v5.0.0", both=True))
    assert text.endswith(
        "\n\n⚠️ Пара с сервером «Beta» останется, но переезд пользователей этого сервера на «Beta» работать не "
        "будет: выпуск там (v4.2.0) окажется старше, чем здесь (v5.0.0). Переезд пользователей «Beta» сюда это не "
        "затронет. Заработает, когда «Beta» обновится до v5.0.0"), text


def test_the_dialog_escapes_the_name_of_the_other_server(fleet):
    _pair(fleet, name="A<b>&")
    text = _dialog(fleet, _with_floor(rel("v5.0.0", both=True), "5.0.0"))
    assert "«A&lt;b&gt;&amp;»" in text and "<b>" not in text, text


@pytest.mark.parametrize("pair", [None, "5.0.0"], ids=["no-pair", "the-other-server-is-already-there"])
def test_the_dialog_stays_as_it_was_when_nothing_breaks(fleet, pair):
    if pair:
        _pair(fleet, version=pair, floor=pair)
    text = _dialog(fleet, _with_floor(rel("v5.0.0", both=True), "5.0.0"))
    assert "⚠️" not in text and "Пара" not in text, text
