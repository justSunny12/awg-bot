"""Модуль имён событий `awgbot/proto/events.py` — вывод генератора `tests5/kit/eventsgen.py`.

Имя и варианты заводятся записью каталога `events.toml`; модуль руками не правят. Сторож
сверяет текст модуля с выводом генератора по нынешнему каталогу байт в байт.
"""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.proto import events_load as el
from tests5.kit import eventsgen
from tests5.kit.arch import ROOT


def test_the_constants_module_is_the_output_of_the_generator():
    want = eventsgen.render(eventsgen.TOML.read_text(encoding="utf-8"))
    assert eventsgen.OUT == ROOT / "awgbot" / "proto" / "events.py" and eventsgen.TOML == el.PATH
    assert eventsgen.OUT.read_text(encoding="utf-8") == want, (
        "awgbot/proto/events.py — не вывод генератора: имя заводится записью events.toml, "
        "модуль пересобирает python -m tests5.kit.eventsgen")


def test_the_generated_module_names_exactly_the_records_of_the_catalog():
    """Константы — ровно записи каталога (события и сигналы), каждая равна своему имени; таблица
    вариантов — ровно события, которые видит загрузчик каталога."""
    text = eventsgen.TOML.read_text(encoding="utf-8")
    ns: dict[str, object] = {}
    exec(compile(eventsgen.render(text), "events.py", "exec"), ns)
    names = {k for k in ns if k.startswith(("evt_", "sig_"))}
    records = {kind for kind, _ in eventsgen.records(text)}
    assert names == records, sorted(names ^ records)
    assert all(ns[k] == k for k in names)
    catalog = ns["CATALOG"]
    assert isinstance(catalog, dict) and set(catalog) == set(el.catalog()), "события каталога — ровно записи evt_"
    assert ns["AREAS"] == ev.AREAS == eventsgen.AREAS


def test_the_check_mode_sees_a_hand_edit(tmp_path):
    """Сторож сторожа: `--check` отвечает 1 на правку руками и 0 на собственный вывод."""
    out = tmp_path / "events.py"
    want = eventsgen.render(eventsgen.TOML.read_text(encoding="utf-8"))
    out.write_text(want.replace("CATALOG", "CATALOG ", 1), encoding="utf-8")
    assert eventsgen.main(["--check", "--out", str(out)]) == 1
    assert eventsgen.main(["--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == want
    assert eventsgen.main(["--check", "--out", str(out)]) == 0


def test_an_area_out_of_the_list_is_refused():
    try:
        eventsgen.render('[evt_nowhere_thing_done]\n')
    except eventsgen.GenError as e:
        assert "nowhere" in str(e)
    else:
        raise AssertionError("область вне перечня генератора принята")
