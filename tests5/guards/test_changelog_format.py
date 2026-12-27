"""docs/CHANGELOG.md — источник тел выпусков, docs/releases/vX.json — источник метаданных
выпуска (awg-bot-release.json). Условия обновления (минимум, линия) — только в метаданных;
тело — для людей: машинных строк и условий на другую роль в нём нет с 3.3.2. С линии 5.0.0
каждый выпуск — всему парку, минимум один на выпуск и обязан быть выпуском из журнала: иначе
ступень ведёт в версию, которой не было. История ниже линии адресовалась ролям: её минимум
роли — выпуск, который этой роли адресовался.

Записи до 3.3.0 назначали адресатов хэштегами первого блока — они читаются только как
история адресатов (кому выпуск уехал), их правила проверяли читатели прежних линий.
"""
from __future__ import annotations

import json
import re

import pytest

from awgbot.agent.updates.github import meta as release_meta
from awgbot.common import version as _version
from awgbot.proto import release
from tests5.kit.arch import ROOT

pytestmark = pytest.mark.unit

RELEASES = ROOT / "docs" / "releases"
META_FROM = (3, 3, 0)             # первая запись с метаданными
META_ONLY_FROM = (3, 3, 2)        # с неё машинных строк в теле нет — только метаданные
_HEAD = re.compile(r"^## (v\d+\.\d+\.\d+(?:\.\d+)?) — .*$", re.M)


def _blocks(text: str):
    """(тег, первый блок записи, остальное тело) по журналу."""
    heads = list(_HEAD.finditer(text))
    for i, m in enumerate(heads):
        body = text[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)].strip()
        first, _, rest = body.partition("\n\n")
        yield m.group(1), [ln.strip() for ln in first.splitlines() if ln.strip()], rest.splitlines()


def _journal():
    return list(_blocks((ROOT / "docs" / "CHANGELOG.md").read_text(encoding="utf-8")))


def _ver(tag: str) -> tuple:
    return tuple(int(x) for x in tag.lstrip("v").split("."))


def _meta(tag: str):
    """Метаданные записи из docs/releases (None — файла нет)."""
    path = RELEASES / f"{tag}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def below_line(raw: str) -> bool:
    """Версия ниже линии выпуска (сравнение по X.Y.Z, хотфикс не в счёт) или не читается."""
    have, line = _version.parse(raw), _version.parse(release.LINE)
    return have is None or line is None or have[:3] < line[:3]


def _audience(entries, meta_of) -> dict[str, set[str]]:
    """Версия → роли, которым выпуск адресовался (метаданные; без них — хэштеги истории). Выпуск
    линии адресата не несёт — он всему парку."""
    out: dict[str, set[str]] = {}
    for tag, lines, _ in entries:
        roles: set[str] = set()
        for ln in lines:
            if ln == "#all_bots":
                roles |= {"main", "gw"}
            elif ln == "#main_bot":
                roles.add("main")
            elif ln == "#gw_bot":
                roles.add("gw")
            m = re.fullmatch(r"#requires_(main|gw)_.*", ln)
            if m:
                roles.add(m.group(1))
        if not any(ln.startswith("#") for ln in lines):
            roles = {"main", "gw"}            # выпуски до хэштегов — общие
        meta = meta_of(tag)
        if meta is not None:
            roles = set(meta.get("roles") or {}) if below_line(str(meta.get("version", ""))) else {"main", "gw"}
        out[tag[1:]] = roles
    return out


_DRAFT = re.compile(r"#(gw_needs_main|main_needs_gw|needs_main|needs_gw)_")
_MACHINE_ANY = re.compile(r"#(requires_(main|gw)_|awg_gen\d|main_bot\b|gw_bot\b|all_bots\b)")


def body_problems(tag: str, lines: list[str], rest: list[str]) -> list[str]:
    """Тело записи: условия на другую роль — никогда; машинные строки — не с 3.3.2."""
    out = [f"{tag}: «{ln}» — условие на другую роль пишется только в метаданных"
           for ln in list(lines) + list(rest) if _DRAFT.search(ln)]
    if _ver(tag)[:3] >= META_ONLY_FROM:
        out += [f"{tag}: «{ln.strip()}» — машинная строка в теле: условия только в метаданных"
                for ln in list(lines) + list(rest) if _MACHINE_ANY.search(ln)]
    return out


def floor_problems(tag: str, meta, audience: dict[str, set[str]]) -> list[str]:
    """Минимум выпуска линии — выпуск из журнала; у истории минимум каждой роли — выпуск,
    адресованный этой роли."""
    if meta is not None and not below_line(str(meta.get("version", ""))):
        floor = meta.get("requires")
        return [] if floor in audience else [f"{tag}: минимум {floor} — такого выпуска нет"]
    out = []
    for role, data in ((meta or {}).get("roles") or {}).items():
        floor = data.get("requires")
        if floor not in audience or role not in audience[floor]:
            out.append(f"{tag}: минимум {floor} для роли {role} — тот выпуск роли не адресовался")
    return out


def file_problems(name: str, meta) -> list[str]:
    """Файл метаданных: версия — имя файла; выпуск линии — проверка разбора выпуска целиком.
    Файлы ниже линии — история: обновление их не рассматривает."""
    version = str((meta or {}).get("version", ""))
    if f"v{version}" != name:
        return [f"{name}.json: версия {version!r} не совпадает с именем файла"]
    if below_line(version):
        return []
    try:
        release_meta.check(meta, name)
    except release_meta.MetaError as e:
        return [f"{name}.json: {e}"]
    return []


def generation_problems(files: dict[str, dict], supply: int) -> list[str]:
    """Поколение AmneziaWG с ростом версии не убывает, и поставка дерева — не ниже последнего выпуска: выпуск
    поколения ниже стоящего хосты не ставят (откат кода ядро не возвращает)."""
    out, top, seen = [], 0, ""
    for tag in sorted(files, key=_ver):
        gen = int(files[tag]["awg_gen"])
        if gen < top:
            out.append(f"{tag}: поколение {gen} ниже, чем у {seen} ({top})")
        else:
            top, seen = gen, tag
    if supply < top:
        out.append(f"install/awg.lock: поколение {supply} ниже, чем у {seen} ({top})")
    return out


# ── настоящий журнал ─────────────────────────────────────────────────────────

def test_the_journal_and_the_metadata_are_read():
    """Сторож не зелёный по пустоте: записи журнала и файлы метаданных находятся."""
    entries = _journal()
    assert len(entries) >= 50, f"записей журнала {len(entries)}"
    assert sum(1 for tag, *_ in entries if _meta(tag) is not None) >= 5, "записей с метаданными почти нет"


def test_bodies_are_for_people():
    bad = [p for tag, lines, rest in _journal() for p in body_problems(tag, lines, rest)]
    assert not bad, "\n".join(bad)


def test_every_minimum_is_a_release_that_was_received():
    entries = _journal()
    audience = _audience(entries, _meta)
    bad = [p for tag, *_ in entries for p in floor_problems(tag, _meta(tag), audience)]
    assert not bad, "\n".join(bad)


def test_every_metadata_file_is_valid_and_named_by_its_version():
    """docs/releases/vX.json — то, что выпуск загрузит вторым ассетом. Файл опережает
    запись журнала (пишется до выпуска)."""
    files = sorted(RELEASES.glob("v*.json"))
    assert files, "файлов метаданных нет"
    bad = [p for f in files for p in file_problems(f.stem, json.loads(f.read_text(encoding="utf-8")))]
    assert not bad, "\n".join(bad)


def test_the_generation_never_goes_down():
    files = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in RELEASES.glob("v*.json")}
    supply = _version.supply(_version.AWG_LOCK).generation
    assert supply > 0, "поколение поставки не прочитано"
    bad = generation_problems(files, supply)
    assert not bad, "\n".join(bad)


# ── сторож сторожа: подложенные записи ───────────────────────────────────────

def _m(version: str, requires: str = "5.0.0", **extra) -> dict:
    return {"schema": release_meta.SCHEMA, "version": version, "awg_gen": 1, "compat_floor": "5.0.0",
            "requires": requires, **extra}


def test_the_body_checker_catches_machine_lines_and_conditions():
    assert body_problems("v5.0.1", ["- исправлено"], ["- текст"]) == []
    assert body_problems("v3.3.0", ["#requires_main_3.2.0", "#awg_gen1"], []) == [], "до 3.3.2 строки законны"
    assert body_problems("v5.0.1", ["#requires_main_5.0.0"], []), "машинная строка в первом блоке"
    assert body_problems("v5.0.1", ["- текст"], ["см. #awg_gen1"]), "машинная строка в теле"
    assert body_problems("v3.2.9", ["#needs_main_3.3.0"], []), "условие на другую роль"


def test_the_floor_checker_catches_a_minimum_that_was_never_released():
    entries = [("v4.2.0", ["#requires_main_4.1.0"], []), ("v5.0.0", [], []), ("v5.0.1", [], [])]
    metas = {"v5.0.0": _m("5.0.0", "4.2.0"), "v5.0.1": _m("5.0.1")}
    audience = _audience(entries, metas.get)
    assert audience["5.0.1"] == {"main", "gw"}, "выпуск линии — всему парку"
    assert floor_problems("v5.0.1", metas["v5.0.1"], audience) == []
    assert floor_problems("v5.0.0", metas["v5.0.0"], audience) == [], "минимум — выпуск истории только серверу"
    assert floor_problems("v5.0.2", _m("5.0.2", "5.0.9"), audience) == ["v5.0.2: минимум 5.0.9 — такого выпуска нет"]


def test_the_history_keeps_its_role_floors():
    """Ниже линии выпуски адресовались ролям: минимум роли — выпуск, который ей адресовался."""
    entries = [("v4.1.0", ["#requires_main_4.0.0"], []), ("v4.2.0", [], [])]
    history = {"v4.2.0": {"schema": 1, "version": "4.2.0", "roles": {"gw": {"requires": "4.1.0"}}}}
    audience = _audience(entries, history.get)
    assert floor_problems("v4.2.0", history["v4.2.0"], audience) == [
        "v4.2.0: минимум 4.1.0 для роли gw — тот выпуск роли не адресовался"]


def test_the_file_checker_catches_a_wrong_name_and_a_broken_release_of_the_line():
    assert file_problems("v5.0.1", _m("5.0.1")) == []
    assert file_problems("v5.0.2", _m("5.0.1")), "версия не имя файла"
    assert file_problems("v5.0.1", {k: v for k, v in _m("5.0.1").items() if k != "compat_floor"}), \
        "выпуск линии без линии"
    assert file_problems("v5.0.1", {k: v for k, v in _m("5.0.1").items() if k != "requires"}), \
        "выпуск линии без минимума"
    assert file_problems("v4.2.0", {"schema": 1, "version": "4.2.0", "roles": {}}) == [], "история ниже линии"


def test_the_generation_checker_catches_a_step_down():
    up = {"v5.0.9": {"awg_gen": 1}, "v5.0.10": {"awg_gen": 2}}
    assert generation_problems(up, 2) == []
    assert generation_problems(up, 1), "поставка ниже последнего выпуска"
    assert generation_problems({**up, "v5.1.0": {"awg_gen": 1}}, 2), "выпуск ниже предыдущего"
