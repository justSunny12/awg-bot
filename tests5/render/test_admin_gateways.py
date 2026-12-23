"""Строка доступа через шлюзы на главной администратора (`render/panel/admin.rf_status_line`) со шлюзами: несущий
трафик и резерв дают те же строки состояния, что эталоны главной (блок между метриками и счётчиком «на связи»);
без шлюзов — прежняя строка в одну; доступ, которого администратор не видит, строки не даёт и при шлюзах.

Цена ошибки: администратор не видит, какой шлюз несёт трафик и жив ли резерв, или видит строку шлюзов при
выключенном доступе.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.render.panel import admin as words

SCREENS = Path(__file__).resolve().parents[1] / "bot" / "screens" / "admin" / "main.txt"
USER = "test_bot"
NASPI = words.Gw(slot=1, name="NASPi")
PI4 = words.Gw(slot=2, name="Pi4")


def _status(shot: str) -> str:
    """Строки состояния эталона: от первой строки после пустой, что следует за метриками, до счётчика «📶»."""
    lines = SCREENS.read_text(encoding="utf-8").splitlines()
    start = lines.index(next(ln for ln in lines if ln.startswith(f"### {shot} — ")))
    block = lines[start + 1:]
    block = block[:next((i for i, ln in enumerate(block) if ln.startswith("### ")), len(block))]
    metrics = next(i for i, ln in enumerate(block) if ln.startswith("📈"))
    gap = block.index("", metrics)
    online = next(i for i, ln in enumerate(block) if ln.startswith("📶"))
    return "\n".join(block[gap + 1:online])


CASES = {
    "adm.main.gw": ("up", words.Gateways(NASPI, [(PI4, "alive")])),
    "adm.main.gw.label": ("up", words.Gateways(words.Gw(slot=1, name="NASPi", label="офис"), [])),
    "adm.main.gw.checking": ("up", words.Gateways(NASPI, [(PI4, "checking")])),
    "adm.main.gw.standby_dead": ("up", words.Gateways(NASPI, [(PI4, "silent")])),
    "adm.main.gw.both_down": ("down", words.Gateways(NASPI, [(PI4, "silent")])),
    "adm.main.gw.down.standby_alive": ("down", words.Gateways(NASPI, [(PI4, "alive")])),
    "adm.main.gw.slot2": ("up", words.Gateways(PI4, [(NASPI, "checking")])),
    "adm.main.down": ("down", words.Gateways(NASPI, [])),
    "adm.main.upd_run": ("up", words.Gateways(NASPI, [(PI4, "checking")])),
}


@pytest.mark.parametrize("shot", sorted(CASES))
def test_the_status_line_with_gateways_is_the_line_of_the_reference(shot):
    rf, gws = CASES[shot]
    assert words.rf_status_line(rf, gws, USER) == _status(shot)


def test_access_the_admin_does_not_see_gives_no_line_even_with_gateways():
    assert _status("adm.main.rf_kept") == ""
    assert words.rf_status_line("", words.Gateways(NASPI, [(PI4, "alive")]), USER) == ""


def test_a_layer_that_did_not_come_up_blames_no_gateway_and_promises_nothing():
    """Обвязка не встала: строка одна и та же с шлюзами и без них — шлюзы ни при чём, и само это не пройдёт."""
    line = words.rf_status_line("broken")
    assert line == words.rf_status_line("broken", words.Gateways(NASPI, [(PI4, "silent")]), USER)
    assert line == _status("adm.main.rt_off")
    assert "\n" not in line and "NASPi" not in line
    assert line not in (words.rf_status_line("down"), words.rf_status_line("up"))


@pytest.mark.parametrize("rf", ["up", "down"])
def test_without_gateways_the_line_is_the_one_line_of_before(rf):
    before = words.rf_status_line(rf)
    assert "\n" not in before
    assert words.rf_status_line(rf, words.Gateways(None, []), USER) == before


def test_the_whole_main_carries_the_line_of_gateways_between_metrics_and_counters():
    from datetime import datetime, timezone

    from awgbot.render.clock import Clock
    gws = words.Gateways(NASPI, [(PI4, "alive")])
    text = words.main_text(Clock(tz=timezone.utc, now=datetime(2026, 9, 15, 7, tzinfo=timezone.utc)), USER,
                           host="pi", alive=True, uptime=None, metrics=None, rf="up", online=(0, 0), expiring=0,
                           unassigned=0, traffic=words.Traffic(month=0, rf=0, rf_on=False, rf_fault=False),
                           tail=words.Tail(), at=None, gateways=gws)
    lines = text.splitlines()
    status = words.rf_status_line("up", gws, USER).splitlines()
    at = lines.index(status[0])
    assert lines[at:at + 2] == status and lines[at - 1] == "" and lines[at + 2].startswith("📶")


def test_names_are_escaped_and_a_slot_missing_from_the_list_is_named_by_its_number():
    odd = words.Gw(slot=3, name="<b>&", label="x<y")
    line = words.rf_status_line("down", words.Gateways(odd, []), "")
    assert "&lt;b&gt;&amp; (x&lt;y)" in line and "<b>" not in line
    unnamed = words.rf_status_line("down", words.Gateways(words.Gw(slot=4), []), "")
    assert words.rf_status_line("down", words.Gateways(words.Gw(slot=4, name="шлюз 4"), []), "") == unnamed


def test_without_the_bot_name_names_and_reserve_are_plain_text():
    line = words.rf_status_line("down", words.Gateways(NASPI, [(PI4, "alive")]), "")
    assert "<a " not in line and "NASPi" in line


def test_the_reserve_shown_is_the_first_one_and_any_silent_reserve_colours_the_state():
    third = words.Gw(slot=3, name="Pi5")
    calm = words.rf_status_line("up", words.Gateways(NASPI, [(PI4, "alive"), (third, "checking")]), USER)
    loud = words.rf_status_line("up", words.Gateways(NASPI, [(PI4, "alive"), (third, "silent")]), USER)
    assert "gw-3" not in calm and "gw-3" not in loud
    assert calm.splitlines()[1] == loud.splitlines()[1]
    assert calm.splitlines()[0] != loud.splitlines()[0]
    assert words.rf_status_line("up", words.Gateways(NASPI, [(PI4, "alive")]), USER).splitlines()[0] \
        == calm.splitlines()[0]
