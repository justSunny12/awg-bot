"""Эталоны экранов: экраны 4.2.0 сервера без резерва (`ids-420.txt`) с объявленными разделами расхождениями,
сравнение с диффом, перезапись только по `AWG_UPDATE_SCREENS=1` и только снятых блоков; блок — в файле своего раздела,
у каждого — сценарий.

Цена ошибки: разбор, который теряет пустую строку тела или порядок, переписывает чужие эталоны при первой
перезаписи; сравнение, которое молча принимает расхождение, превращает эталон 4.2.0 в снимок нового поведения;
пропавший сценарий или эталон, о котором никто не сказал, — экран без проверки.
"""
from __future__ import annotations

import pathlib
import shutil

import pytest

from tests5.bot.screens.kit import catalog, owners, scenarios

IDS_4_2 = catalog.HERE / "ids-420.txt"       # набор 4.2.0: не меняется никогда, расхождения — `ADDED`, `REMOVED`


@pytest.fixture
def folder(tmp_path: pathlib.Path) -> pathlib.Path:
    for name in catalog.FILES:
        shutil.copytree(catalog.HERE / name, tmp_path / name)
    return tmp_path


def _files() -> list[pathlib.Path]:
    return sorted(p for name in catalog.FILES for p in (catalog.HERE / name).glob("*.txt"))


def test_the_reference_set_is_4_2_without_reserve_but_the_declared_difference():
    ids = {sid for name in catalog.FILES for sid in catalog.load(name)}
    was = set(IDS_4_2.read_text(encoding="utf-8").split())
    added, removed = scenarios.added(), scenarios.removed()
    assert len(was) == 1200
    assert removed <= was and not added & was, "объявлено не то расхождение с 4.2.0"
    assert ids - was == added and was - ids == removed
    assert added <= scenarios.covered(), "новый экран без сценария"


def test_every_reference_has_a_scenario_and_every_scenario_a_reference():
    covered = scenarios.covered()
    assert covered <= {sid for name in catalog.FILES for sid in catalog.load(name)}, "сценарий без эталона"
    assert [p for name in catalog.FILES for p in catalog.lost(name, covered)] == []


def test_every_reference_file_belongs_to_a_section_and_is_well_formed():
    files = _files()
    assert len(files) > 20
    for path in files:
        name, text = path.parent.name, path.read_text(encoding="utf-8")
        assert path.stem in owners.OWNERS[name], path
        assert "adm.rsv" not in text and "tj4" not in text, path
        blocks = catalog.parse(text)
        assert catalog.dump(blocks) == text, f"{path}: разбор и сборка — не байт в байт"
        for sid, (title, block) in blocks.items():
            first, second = block.split("\n")[:2]
            assert sid.startswith(catalog.PREFIX[name]) and title, sid
            assert first == f"### {sid} — {title}" and second.startswith("> "), sid


# ── раздел-владелец ──────────────────────────────────────────────────────────

TABLE: owners.Table = {"client": {"main": ("cl.link",), "rf": ("cl.link.rf",), "twin": ("cl.two",), "pair": ("cl.two",)}}


def test_the_longest_family_owns_the_reference():
    assert owners.owner("client", "cl.link", TABLE) == owners.owner("client", "cl.link.list.press", TABLE) == "main"
    assert owners.owner("client", "cl.link.rf", TABLE) == owners.owner("client", "cl.link.rf.live", TABLE) == "rf"
    assert owners.owner("client", "cl.link.rf_hidden", TABLE) == "main", "семейство — до точки, а не по началу слова"


@pytest.mark.parametrize("sid, what", [("cl.x", "нет раздела"), ("cl.linked", "нет раздела"), ("cl.two.a", "у двух разделов")])
def test_a_reference_of_nobody_or_of_two_is_refused(sid, what):
    with pytest.raises(AssertionError, match=what):
        owners.owner("client", sid, TABLE)


def test_a_block_in_the_file_of_another_section_is_refused(folder):
    path = folder / "client" / "start.txt"
    path.write_text(path.read_text(encoding="utf-8") + "\n### cl.main.x — чужой\n> /start\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="cl.main.x — раздела main"):
        catalog.load("client", folder)


# ── сценарии ─────────────────────────────────────────────────────────────────

def test_scenario_modules_are_found_by_their_shots(tmp_path):
    (tmp_path / "test_a.py").write_text("SHOTS = ()\n")
    (tmp_path / "test_b.py").write_text("SHOTS: tuple = ()\n")
    (tmp_path / "test_c.py").write_text("from x import SHOTS\n\ndef f():\n    SHOTS = 1\n")
    (tmp_path / "helper.py").write_text("SHOTS = ()\n")
    assert scenarios.found(tmp_path) == ["test_a", "test_b"]
    assert {"test_subscription", "test_profile_card", "test_pair_admin"} <= set(scenarios.found())


# ── разбор ───────────────────────────────────────────────────────────────────

def test_a_body_with_blank_lines_stays_one_block():
    text = "### cl.a — первый\n> /start\n+ send #2\nстрока\n\nпосле пустой\n\n### cl.b — второй\n> press m:x\n= edit #1\nx\n"
    blocks = catalog.parse(text)
    assert list(blocks) == ["cl.a", "cl.b"]
    assert blocks["cl.a"] == ("первый", "### cl.a — первый\n> /start\n+ send #2\nстрока\n\nпосле пустой\n")
    assert catalog.dump(blocks) == text


@pytest.mark.parametrize("text, what", [
    ("### cl.a — x\n> /start\n\n### cl.a — y\n> /start\n", "повторён"),
    ("### cl.a — x\n> /start\n### cl.b — y\n> /start\n", "пустой строкой"),
    ("лишнее\n### cl.a — x\n> /start\n", "не с «### »"),
])
def test_a_malformed_file_is_refused(text, what):
    with pytest.raises(AssertionError, match=what):
        catalog.parse(text)


# ── сравнение и перезапись ───────────────────────────────────────────────────

def _all(folder: pathlib.Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*.txt")}


def _first(folder: pathlib.Path, name: str) -> tuple[str, str]:
    sid, (_, block) = next(iter(catalog.load(name, folder).items()))
    return sid, block


def test_a_mismatch_fails_with_a_diff_and_leaves_the_files(folder, monkeypatch):
    monkeypatch.delenv(catalog.UPDATE_ENV, raising=False)
    before = _all(folder)
    for name in ("client", "admin"):
        sid, block = _first(folder, name)
        catalog.check(name, {sid: block}, folder)
        with pytest.raises(AssertionError, match=r"(?s)разошлись.*\+ПРАВКА"):
            catalog.check(name, {sid: block + "ПРАВКА\n"}, folder)
    with pytest.raises(AssertionError, match="эталона нет"):
        catalog.check("client", {"cl.main.new": "### cl.main.new — новый\n> /start\n"}, folder)
    assert _all(folder) == before


def test_update_rewrites_only_the_named_blocks_of_their_sections(folder, monkeypatch):
    monkeypatch.setenv(catalog.UPDATE_ENV, "1")
    sid, block = _first(folder, "guest")
    path = f"guest/{owners.owner('guest', sid)}.txt"
    before, want = _all(folder), catalog.parse((folder / path).read_text(encoding="utf-8"))
    new = {f"{sid}.zz-new": f"### {sid}.zz-new — новый\n> /start\n"}
    catalog.check("guest", {sid: block + "ПРАВКА\n", **new}, folder)
    after, got = _all(folder), catalog.parse((folder / path).read_text(encoding="utf-8"))
    assert {p for p in before if before[p] != after[p]} == {path} and before.keys() == after.keys()
    assert list(got) == [*want, f"{sid}.zz-new"], "порядок прежний, новый — в конец"
    assert got[sid][1] == block + "ПРАВКА\n"
    assert {k: v for k, v in got.items() if k in want and k != sid} == {k: v for k, v in want.items() if k != sid}


def test_update_needs_exactly_one(folder, monkeypatch):
    monkeypatch.setenv(catalog.UPDATE_ENV, "yes")
    sid, block = _first(folder, "guest")
    with pytest.raises(AssertionError, match="разошлись"):
        catalog.check("guest", {sid: block + "x\n"}, folder)


def test_an_id_of_another_role_is_refused(folder):
    with pytest.raises(AssertionError, match="не своей роли"):
        catalog.check("guest", {"cl.x": "### cl.x — x\n> /start\n"}, folder)


def test_a_lost_scenario_is_seen(folder):
    covered = scenarios.covered()
    sid, _ = _first(folder, "client")
    found = catalog.lost("client", covered - {sid}, folder)
    assert len(found) == 1 and found[0].startswith(f"{sid}: ")
