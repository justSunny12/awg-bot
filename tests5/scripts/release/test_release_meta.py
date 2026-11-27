"""Метаданные релиза (awg-bot-release.json, форма `meta.SCHEMA`): что боты принимают и что
отвергают, и инструмент выпуска tools/release_meta.py — строит то же из
аргументов, awgbot/__version__.py и install/awg.lock."""
from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.agent.updates.github import meta as m
from tools import release_meta as tool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]


def _meta(version="3.3.1", roles=None, **over):
    data = {"schema": m.SCHEMA, "version": version, "awg_gen": 1, "compat_floor": "5.0.0",
            "roles": roles if roles is not None else {
                "main": {"requires": "3.3.0"},
                "gw": {"requires": "3.3.0"}}}
    data.update(over)
    return data


def test_a_valid_file_is_accepted_and_read():
    meta = m.parse(json.dumps(_meta()).encode(), "v3.3.1")
    assert m.requires(meta) == {"main": (3, 3, 0), "gw": (3, 3, 0)}


def test_unknown_keys_and_roles_are_skipped_new_fields_come_with_the_same_schema():
    meta = _meta(extra={"x": 1})
    meta["roles"]["main"]["later"] = "3.4.0"
    meta["roles"]["future"] = {"anything": True}                 # роль будущей версии
    assert m.check(meta, "v3.3.1") is meta
    assert m.requires(meta) == {"main": (3, 3, 0), "gw": (3, 3, 0)}, "неизвестная роль — не адресат"


@pytest.mark.parametrize("why, meta, tag", [
    ("нет requires у роли", _meta(roles={"main": {}}), "v3.3.1"),
    ("версия не тег", _meta("3.3.2"), "v3.3.1"),
    ("неизвестная схема", _meta(schema=1), "v3.3.1"),
    ("нет поколения", _meta(awg_gen=None), "v3.3.1"),
    ("нет линии совместимости", _meta(compat_floor=None), "v3.3.1"),
    ("линия не версия в три цифры", _meta(compat_floor="5.0"), "v3.3.1"),
    ("пустые адресаты", _meta(roles={}), "v3.3.1"),
    ("ни одной известной роли", _meta(roles={"all": {"requires": "3.3.0"}}), "v3.3.1"),
    ("не объект", [1, 2], "v3.3.1"),
])
def test_broken_metadata_is_refused(why, meta, tag):
    with pytest.raises(m.MetaError):
        m.check(meta, tag)


def test_the_description_of_release_4_2_0_is_refused():
    with pytest.raises(m.MetaError):
        m.parse((ROOT / "docs" / "releases" / "v4.2.0.json").read_bytes(), "v4.2.0")


@pytest.mark.parametrize("schema, ok", [(1, False), (2, True)])
def test_the_former_form_is_refused_by_its_number_alone(schema, ok):
    """То же описание 4.2.0 с линией и версией под тег: решает только номер формы."""
    doc = json.loads((ROOT / "docs" / "releases" / "v4.2.0.json").read_text(encoding="utf-8"))
    doc.update(schema=schema, version="5.0.0", compat_floor="5.0.0")
    if ok:
        assert m.check(doc, "v5.0.0") is doc
    else:
        with pytest.raises(m.MetaError):
            m.check(doc, "v5.0.0")


def test_garbage_and_oversize_are_refused():
    with pytest.raises(m.MetaError):
        m.parse(b"\xff not json", "v3.3.1")
    big = json.dumps(_meta(pad="x" * (m.META_MAX + 1))).encode()
    with pytest.raises(m.MetaError):
        m.parse(big, "v3.3.1")


def test_the_tool_builds_the_same_from_arguments_version_and_lock():
    ver, gen = tool.installed_version(), tool.awg_generation()
    meta = tool.build(ver, gen, main="3.2.0", gw="3.2.0")
    floor = tool.compat_floor()                                # линия совместимости — из кода сборки
    assert meta == {"schema": m.SCHEMA, "version": ver, "awg_gen": gen, "compat_floor": floor,
                    "roles": {"main": {"requires": "3.2.0"}, "gw": {"requires": "3.2.0"}}}
    meta = tool.build("3.3.1", 1, main="3.3.0", gw="3.3.0")
    assert meta == _meta(compat_floor=floor)


def _run(*args):
    return subprocess.run([sys.executable, "-m", "tools.release_meta", *args], cwd=ROOT,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_the_tool_checks_files(tmp_path):
    good = tmp_path / "v3.3.1.json"
    good.write_text(json.dumps(_meta()), encoding="utf-8")
    assert _run("--check", str(good), "--expect-version", "3.3.1").returncode == 0
    wrong = _run("--check", str(good), "--expect-version", "3.3.2")
    assert wrong.returncode == 1 and "3.3.2" in wrong.stderr
    named = tmp_path / "v3.3.0.json"
    named.write_text(json.dumps(_meta()), encoding="utf-8")
    assert _run("--check", str(named)).returncode == 1, "версия в файле не равна имени файла"
    assert _run("--main").returncode == 2
    huge = tmp_path / "v3.3.3.json"
    huge.write_text(json.dumps(_meta("3.3.3", pad="x" * m.META_MAX)), encoding="utf-8")
    assert _run("--check", str(huge)).returncode == 1, "предел — как у бота"


def test_the_check_compares_the_generation_with_the_lock(tmp_path):
    ver, gen = tool.installed_version(), tool.awg_generation()
    path = tmp_path / f"v{ver}.json"
    path.write_text(json.dumps(_meta(ver, {"main": {"requires": "3.2.0"}}, awg_gen=gen)), encoding="utf-8")
    assert _run("--check", str(path), "--expect-version", ver).returncode == 0
    path.write_text(json.dumps(_meta(ver, {"main": {"requires": "3.2.0"}}, awg_gen=gen + 1)), encoding="utf-8")
    bad = _run("--check", str(path), "--expect-version", ver)
    assert bad.returncode == 1 and "awg.lock" in bad.stderr


def test_the_compat_line_is_required_and_read_from_the_metadata():
    """`compat_floor` — линия совместимости поставки: без неё или не версией в три
    цифры выпуск не рассматривается; линия кода сборки — линия выпуска."""
    from awgbot.proto import release as line
    from awgbot.agent.updates.github import release as ghrel
    assert m.compat_floor(m.check(_meta(compat_floor="5.0.0"), "v3.3.1")) == "5.0.0"
    for bad in ("5.0", "5.0.0.1", "v5.0.0", 5, None, ["5.0.0"]):
        with pytest.raises(m.MetaError):
            m.check(_meta(compat_floor=bad), "v3.3.1")
    assert tool.compat_floor() == line.LINE
    release = ghrel.Release(tag="v3.3.1", version=(3, 3, 1), body="", asset_url="u", sha256="b" * 64,
                              meta=_meta(compat_floor="5.0.0"))
    assert release.line() == "5.0.0"
    assert dataclasses.replace(release, meta=None).line() == "", "без метаданных линия неизвестна"


def test_the_check_compares_the_compat_line_with_the_code(tmp_path):
    """Сборка: линия в файле обязана равняться COMPAT_FLOOR кода; файл без неё или
    не версией в поле — отказ выпуска."""
    ver, gen, floor = tool.installed_version(), tool.awg_generation(), tool.compat_floor()
    path = tmp_path / f"v{ver}.json"
    roles = {"main": {"requires": "3.2.0"}}
    path.write_text(json.dumps(_meta(ver, roles, awg_gen=gen, compat_floor=floor)), encoding="utf-8")
    assert _run("--check", str(path), "--expect-version", ver).returncode == 0
    path.write_text(json.dumps({k: v for k, v in _meta(ver, roles, awg_gen=gen).items() if k != "compat_floor"}),
                    encoding="utf-8")
    assert _run("--check", str(path), "--expect-version", ver).returncode == 1, "файл без линии прошёл сборку"
    path.write_text(json.dumps(_meta(ver, roles, awg_gen=gen, compat_floor="99.0.0")), encoding="utf-8")
    bad = _run("--check", str(path), "--expect-version", ver)
    assert bad.returncode == 1 and "линия совместимости" in bad.stderr and floor in bad.stderr, bad.stderr
    path.write_text(json.dumps(_meta(ver, roles, awg_gen=gen, compat_floor="5.0")), encoding="utf-8")
    bad = _run("--check", str(path))
    assert bad.returncode == 1 and "линии совместимости" in bad.stderr, bad.stderr


# ── requires адресатов = COMPAT_FLOOR ───────────────────────────────────────

def test_the_tool_refuses_a_minimum_other_than_the_compat_floor():
    """`--main X --gw X` с X ≠ COMPAT_FLOOR — код 1 и причина: ниже линии совместимости поставка
    не встаёт, и минимум другой версии ушёл бы в выпуск ложным."""
    floor = tool.compat_floor()
    other = "3.3.0" if floor != "3.3.0" else "3.2.0"
    for args in (("--main", other, "--gw", other), ("--main", floor, "--gw", other), ("--gw", other)):
        proc = _run(*args)
        assert proc.returncode == 1 and f"≠ COMPAT_FLOOR {floor}" in proc.stderr, (args, proc.returncode, proc.stderr)
        assert proc.stdout == "", f"при отказе метаданные всё равно напечатаны: {proc.stdout!r}"


def test_the_tool_builds_with_the_minimum_equal_to_the_compat_floor():
    floor = tool.compat_floor()
    for args, roles in ((("--main", floor, "--gw", floor), {"main", "gw"}), (("--main", floor), {"main"})):
        proc = _run(*args)
        assert proc.returncode == 0, (args, proc.stderr)
        meta = json.loads(proc.stdout)
        assert {r: s["requires"] for r, s in meta["roles"].items()} == {r: floor for r in roles}, meta


def test_the_journal_lines_and_conditions_on_the_other_role_are_gone():
    for args in (("--hashtags", "x.json"), ("--main", tool.compat_floor(), "--needs-gw", "5.0.0")):
        assert _run(*args).returncode == 2, args


def test_the_check_of_a_ready_file_does_not_compare_its_minimums_with_the_floor(tmp_path):
    """--check проверяет выпущенный файл (в том числе с другим минимумом) — сверка минимумов
    с нынешней линией ему не нужна."""
    floor = tool.compat_floor()
    old = "3.3.0" if floor != "3.3.0" else "3.2.0"
    path = tmp_path / "v3.3.1.json"
    path.write_text(json.dumps(_meta(roles={"main": {"requires": old}, "gw": {"requires": old}})), encoding="utf-8")
    proc = _run("--check", str(path))
    assert proc.returncode == 0 and "COMPAT_FLOOR" not in proc.stderr, proc.stderr
