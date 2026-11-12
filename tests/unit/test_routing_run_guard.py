"""
Сторож помощников исполнения команд в скриптах поставки: команда — программой
и аргументами, а не строкой.

Скрипты обвязки (сервер AWG, линк слота, шлюз), резолвера и установки модуля
ядра печатают команду человеку и исполняют её помощником `run` (и его соседями
`run_quiet`, `run_t`). Они работают от root, значения приходят из окружения,
настроек и вывода ядра. Пока помощник отдавал строку оболочке (`sh -c "$*"`,
`eval`), значение с «;», кавычкой, `$(…)` или пробелом, прошедшее мимо проверки
формы, становилось командой. Теперь помощник исполняет свои аргументы как есть
(`"$@"`), и сторожить нужно две вещи: тело помощника не разбирает строку
оболочкой, и ни один вызов не передаёт команду одной строкой в кавычках.

Чего сторож не видит: `eval` и `sh -c` вне помощников (чтение строк юнита по
имени, тела помощников локальной сети) — их стерегут тесты своих скриптов.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

INSTALL = Path(__file__).resolve().parents[2] / "install"
HELPERS = ("run", "run_quiet", "run_t")
# скрипт → сколько вызовов помощников в нём самое меньшее (разбор не должен ослепнуть)
SCRIPTS = {
    "routing-host-setup.sh": 20,
    "routing-link-setup.sh": 25,
    "routing-gw-setup.sh": 80,
    "awg-resolver-setup.sh": 3,
    "awg-kernel-install.sh": 3,
}
_STRING_EXEC = re.compile(r"\b(?:sh|bash|dash)\s+-c\b|\beval\b")


def _helper_bodies(text: str) -> dict[str, str]:
    """Тела помощников: однострочные `имя() { … }` и многострочные до строки `}`."""
    out: dict[str, str] = {}
    for name in HELPERS:
        m = re.search(rf"^{name}\(\)\s*\{{(.*?)(?:\}}\s*$|^\}})", text, re.M | re.S)
        if m:
            out[name] = m.group(1)
    return out


def _calls(text: str) -> list[tuple[int, str, str]]:
    """Вызовы помощников: (строка скрипта, помощник, команда — текст за именем до конца строки;
    у `run_t` — за первым аргументом: он текст хвоста для печати, а не команда)."""
    out = []
    for m in re.finditer(r"(?<![\w$-])(run_quiet|run_t|run)[ \t]+(\S[^\n]*)", text):
        start = text.rfind("\n", 0, m.start()) + 1
        if text[start:m.start()].lstrip().startswith("#"):
            continue
        helper, rest = m.group(1), m.group(2)
        if helper == "run_t":
            tail = re.match(r"""(?:'[^']*'|"(?:[^"\\]|\\.)*")\s+(\S.*)""", rest)
            assert tail, f"run_t без текста хвоста первым аргументом: {rest[:80]}"
            rest = tail.group(1)
        out.append((text.count("\n", 0, m.start()) + 1, helper, rest))
    return out


def test_the_scan_knows_every_script_with_such_a_helper():
    have = {p.name for p in INSTALL.rglob("*.sh")
            if re.search(r"^run\(\)", p.read_text(encoding="utf-8"), re.M)}
    assert have == set(SCRIPTS), f"скрипты с помощником run и перечень сторожа разошлись: {sorted(have ^ set(SCRIPTS))}"


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_the_helper_runs_its_arguments_and_never_a_string(name):
    text = (INSTALL / name).read_text(encoding="utf-8")
    bodies = _helper_bodies(text)
    assert "run" in bodies, f"{name}: тело помощника run не найдено — разбор сломался"
    for helper, body in bodies.items():
        assert not _STRING_EXEC.search(body), f"{name}: {helper} снова отдаёт строку оболочке:\n{body}"
        assert '"$@"' in body, f"{name}: {helper} не исполняет свои аргументы как есть:\n{body}"


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_no_call_hands_a_whole_command_as_one_quoted_string(name):
    text = (INSTALL / name).read_text(encoding="utf-8")
    calls = _calls(text)
    assert len(calls) >= SCRIPTS[name], f"{name}: вызовов помощников найдено {len(calls)} — разбор сломался"
    bad = []
    for line, _helper, rest in calls:
        first = re.match(r'"((?:[^"\\]|\\.)*)"', rest)
        # программа в кавычках одним словом ("$AWG_QUICK") — не строка-команда; пробел внутри — строка
        if first and re.search(r"\s", first.group(1)):
            bad.append((line, rest[:80]))
    assert bad == [], f"{name}: команда передана помощнику одной строкой (строка скрипта, вызов): {bad}"


def test_the_call_scan_tells_a_string_from_arguments():
    text = ('run "ip link del $X"\nrun ip link del "$X"\nrun "$AWG_QUICK" up "$IF"\n'
            "run_t '2>/dev/null || true' \"$AWG_QUICK\" down \"$IF\" 2>/dev/null || true\n"
            "# run \"в комментарии\"\n")
    got = _calls(text)
    assert [(line, helper) for line, helper, _ in got] == [(1, "run"), (2, "run"), (3, "run"), (4, "run_t")]
    assert got[0][2].startswith('"ip link del') and got[3][2].startswith('"$AWG_QUICK" down')
