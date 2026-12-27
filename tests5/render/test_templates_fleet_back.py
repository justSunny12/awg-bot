"""Слова возврата вслед за сервером и слова по роли: «последовал вниз»; «не вернулся» вслед за сервером называет обе
версии, кнопку и второй путь; снимок у шлюза убран — без команды возврата; обрыв установки у шлюза — без команды
обновления.

Цена ошибки: администратору шлюза советуют команду, которой у шлюза нет; кнопка без версии ведёт парк неизвестно
куда.
"""
from __future__ import annotations

from datetime import timezone

from awgbot.proto import events as ev
from awgbot.render import events, fleet
from awgbot.render.updates import install_aborted, prev_data_dropped

SLOT = {"id": 4, "name": "Дача"}
TZ = timezone.utc


def _shown(kind: str, variant: str, fields: dict) -> str:
    tmpl = events.find(kind, variant, "admin")
    assert tmpl is not None, f"нет шаблона {kind}.{variant}"
    return tmpl.marked(fields, TZ)


def test_followed_down_names_the_version():
    got = _shown(ev.evt_gateway_followed, "down", {"slot": SLOT, "version": "5.0.1"})
    assert "v5.0.1" in got and not got.endswith(".")


def test_a_gateway_back_below_the_server_names_both_and_where_to_update_it():
    got = _shown(ev.evt_gateway_followed, "down", {"slot": SLOT, "version": "5.0.0", "server": "5.0.1"})
    assert "v5.0.0" in got and "v5.0.1" in got and fleet.PLACE in got


def test_not_back_after_the_server_names_both_versions_and_two_ways():
    got = _shown(ev.evt_gateway_revert_failed, "back", {"slot": SLOT, "version": "5.0.2", "prev": "5.0.1",
                                                      "reason": "gateway", "code": "revert"})
    head, last = got.split("\n")
    assert "v5.0.2" in head and "v5.0.1" in head
    assert "v5.0.2" in last and "🔁" in last and not last.endswith(".")
    assert got != _shown(ev.evt_gateway_revert_failed, "run", {"slot": SLOT, "version": "5.0.2", "prev": "5.0.1",
                                                              "reason": "gateway", "code": "revert"})


def test_the_gateway_words_name_no_terminal_command():
    assert "awg-bot rollback" not in prev_data_dropped("5.0.0", gateway=True)
    assert "awg-bot rollback" in prev_data_dropped("5.0.0")
    assert "awg-bot update" not in install_aborted("x", gateway=True)
    assert "awg-bot update" in install_aborted("x")


def test_the_dropped_snapshot_names_the_term_it_was_dropped_by():
    """7 дней — обычный срок, 30 — дальний предел шлюза; числа те же, что у установщика."""
    import re
    from pathlib import Path
    from awgbot.render import updates
    src = (Path(__file__).resolve().parents[2] / "install/lib/rollback.sh").read_text(encoding="utf-8")
    days = {k: int(re.search(rf"^{k}=(\d+)", src, re.M).group(1))  # type: ignore[union-attr]
            for k in ("PREV_DATA_DAYS", "PREV_DATA_FAR_DAYS")}
    assert (updates.PREV_DAYS, updates.PREV_FAR_DAYS) == (days["PREV_DATA_DAYS"], days["PREV_DATA_FAR_DAYS"])
    normal = prev_data_dropped("5.0.0", gateway=True)
    far = prev_data_dropped("5.0.0", gateway=True, far=True)
    assert str(days["PREV_DATA_DAYS"]) in normal
    assert str(days["PREV_DATA_FAR_DAYS"]) in far
    assert normal.replace(str(days["PREV_DATA_DAYS"]), str(days["PREV_DATA_FAR_DAYS"])) == far
