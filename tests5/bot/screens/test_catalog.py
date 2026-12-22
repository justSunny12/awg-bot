"""Эталоны экранов: экраны 4.2.0 сервера без резерва (`TOTAL_4_2`) и добавленные в 5.0, сравнение с диффом,
перезапись только по `AWG_UPDATE_SCREENS=1` и только блоков со сценарием, потолок «без сценария» только вниз.

Цена ошибки: разбор, который теряет пустую строку тела или порядок, переписывает чужие эталоны при первой
перезаписи; сравнение, которое молча принимает расхождение, превращает эталон 4.2.0 в снимок нового поведения.
"""
from __future__ import annotations

import pathlib
import shutil

import pytest

from tests5.bot.screens import (test_admin_main, test_client_main, test_devices_gen, test_devices_lists,
                                test_holder_main,
                                test_profile_block, test_profile_card, test_profile_create, test_profile_edit,
                                test_profile_expiring, test_profile_extend, test_profiles_list,
                                test_start, test_subscription)
from tests5.bot.screens import test_pair_admin, test_pair_people, test_pair_updates
from tests5.bot.screens.kit import catalog

# без главной «доступ включён, а шлюзов нет»: в 5.0 включить его без шлюзов нельзя; без подписки с накопленным трафиком
# через шлюзы: экран этот трафик не читает
TOTAL_4_2 = 1198
ADDED_5_0 = {"cl.list.held", "cl.main.rf_expired", "cl.main.warned_paused", "cl.sub.unlimited", "cl.sub.blocked",
             "cl.pause.resume.silent"}
SCENARIOS = (test_start, test_client_main, test_subscription, test_holder_main, test_admin_main,
             test_profiles_list, test_profile_card, test_profile_edit, test_profile_extend, test_profile_expiring,
             test_profile_create,
             test_profile_block, test_pair_admin,
             test_pair_people, test_pair_updates, test_devices_gen,
             test_devices_lists)  # модули сценариев стенда: их `SHOTS` опускают потолок


@pytest.fixture
def folder(tmp_path: pathlib.Path) -> pathlib.Path:
    for name in catalog.FILES:
        shutil.copy2(catalog.HERE / f"{name}.txt", tmp_path / f"{name}.txt")
    return tmp_path


def test_the_reference_set_is_4_2_without_reserve():
    files = {name: catalog.load(name) for name in catalog.FILES}
    covered = {s.id for m in SCENARIOS for s in m.SHOTS}
    assert ADDED_5_0 <= files["client"].keys() & covered
    assert sum(len(blocks) for blocks in files.values()) - len(ADDED_5_0) == TOTAL_4_2
    assert [p for name in catalog.FILES for p in catalog.pending_problems(name, covered)] == []
    ids = [sid for b in files.values() for sid in b]
    assert len(ids) == len(set(ids))
    for name, blocks in files.items():
        text = (catalog.HERE / f"{name}.txt").read_text(encoding="utf-8")
        assert "adm.rsv" not in text and "tj4" not in text, name
        for sid, (title, block) in blocks.items():
            first, second = block.split("\n")[:2]
            assert sid.startswith(catalog.PREFIX[name]) and title, sid
            assert first == f"### {sid} — {title}" and second.startswith("> "), sid


@pytest.mark.parametrize("name", catalog.FILES)
def test_parse_and_dump_are_byte_for_byte(name):
    text = (catalog.HERE / f"{name}.txt").read_text(encoding="utf-8")
    assert catalog.dump(catalog.parse(text)) == text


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


def _one(folder: pathlib.Path, name: str) -> tuple[str, str]:
    sid, (_, block) = next(iter(catalog.load(name, folder).items()))
    return sid, block


def test_a_mismatch_fails_with_a_diff_and_leaves_the_file(folder, monkeypatch):
    monkeypatch.delenv(catalog.UPDATE_ENV, raising=False)
    sid, block = _one(folder, "client")
    before = (folder / "client.txt").read_bytes()
    catalog.check("client", {sid: block}, folder)
    with pytest.raises(AssertionError, match=r"(?s)разошлись.*\+ПРАВКА"):
        catalog.check("client", {sid: block + "ПРАВКА\n"}, folder)
    with pytest.raises(AssertionError, match="эталона нет"):
        catalog.check("client", {"cl.new": "### cl.new — новый\n> /start\n"}, folder)
    assert (folder / "client.txt").read_bytes() == before


def test_update_rewrites_only_blocks_with_a_scenario(folder, monkeypatch):
    monkeypatch.setenv(catalog.UPDATE_ENV, "1")
    sid, block = _one(folder, "guest")
    want = catalog.load("guest", folder)
    catalog.check("guest", {sid: block + "ПРАВКА\n", "gst.new": "### gst.new — новый\n> /start\n"}, folder)
    got = catalog.load("guest", folder)
    assert list(got) == [*want, "gst.new"], "порядок прежний, новый — в конец"
    assert got[sid][1] == block + "ПРАВКА\n"
    assert {k: v for k, v in got.items() if k not in (sid, "gst.new")} == \
        {k: v for k, v in want.items() if k != sid}


def test_update_needs_exactly_one(folder, monkeypatch):
    monkeypatch.setenv(catalog.UPDATE_ENV, "yes")
    sid, block = _one(folder, "guest")
    with pytest.raises(AssertionError, match="разошлись"):
        catalog.check("guest", {sid: block + "x\n"}, folder)


def test_an_id_of_another_role_is_refused(folder):
    with pytest.raises(AssertionError, match="не своей роли"):
        catalog.check("guest", {"cl.x": "### cl.x — x\n> /start\n"}, folder)


def test_the_pending_ceiling_only_goes_down(folder):
    name = "client"
    sid, _ = _one(folder, name)
    count = len(catalog.load(name, folder))
    assert catalog.pending_problems(name, set(), folder, {name: count}) == []
    below = catalog.pending_problems(name, {sid}, folder, {name: count})
    above = catalog.pending_problems(name, set(), folder, {name: count - 1})
    assert len(below) == len(above) == 1
    assert f"{count - 1} < {count}" in below[0]
    assert f"{count} > {count - 1}" in above[0]
