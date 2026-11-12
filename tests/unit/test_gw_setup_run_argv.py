"""routing-gw-setup.sh: помощник `run` исполняет команду по аргументам, а не строку.

Прежде `run "строка"` отдавал строку `sh -c` от root, и значение переменной в ней
разбиралось оболочкой второй раз: «;», кавычка или `$(…)` в имени из конфига или
из вывода ядра становились командой. Теперь `run программа аргумент …` — значение
доходит до программы одним словом. Строка печати `  $ …` (её видит человек в
терминале и журнале юнита) — прежняя: те же слова через пробел; хвост вызова
(перенаправление stderr, `|| …`) печатает `run_t`, а сам хвост стоит в коде по месту;
«&&», вывод в файл, переменная перед командой и шаблон имён — `show` с прежней
строкой и явный код по месту. Что строки печати и вызовы программ остались прежними
байт в байт, сверяют эталоны tests/fixtures/shsnap/routing-gw-setup/.

Цена ошибки: вернувшийся `run "…"` с переменной — снова команда от root из
значения, пришедшего каналом; хвост печати, разошедшийся с кодом, — человек в
журнале видит «|| true», а отказ роняет обвязку (или наоборот); код по месту без
проверки режима — режим показа ставит таблицы и пишет файлы.
"""
from __future__ import annotations

import re

import pytest

from tests.unit import _gw_setup_common as _c
from tests.unit._gw_setup_common import _helpers, _sh

pytestmark = pytest.mark.unit

script = _c.script

PLAN_GUARD = '[ "$MODE" = "plan" ] || '


def _code(script: str) -> list[tuple[int, str]]:
    """Строки самого генератора — без тел помощников локальной сети (heredoc в кавычках)."""
    out, tag = [], ""
    for no, line in enumerate(script.splitlines(), 1):
        if tag:
            tag = "" if line == tag else tag
            continue
        m = re.search(r"<<'(\w+)'", line)
        if m:
            tag = m.group(1)
        out.append((no, line))
    return out


def _calls(script: str, name: str) -> list[tuple[int, str]]:
    return [(no, ln) for no, ln in _code(script)
            if re.search(rf"(^|[\s;&|{{(]){name} ", ln) and not ln.lstrip().startswith("#")
            and not re.match(rf"\s*{name}\(\)", ln)]


def _fn_body(script: str, name: str) -> str:
    start = script.index(f"\n{name}() ") + 1
    end = script.index("\n", start) if script[start:].split("\n", 1)[0].rstrip().endswith("}") \
        else script.index("\n}\n", start) + 2
    return script[start:end]


def test_there_is_no_string_form_of_run_left(script):
    stale = [(no, ln) for no, ln in _code(script) if re.search(r'(?<![\w-])run "[^"]* [^"]*"', ln)]
    assert stale == [], f"вызов run строкой (её разобрала бы оболочка второй раз): {stale}"
    assert len(_calls(script, "run")) > 60, "разбор вызовов run сломался"


def test_the_helpers_run_no_string_through_a_shell(script):
    for name in ("show", "run_t", "run"):
        body = _fn_body(script, name)
        assert "sh -c" not in body and "eval" not in body, f"{name}: строка снова уходит оболочке: {body}"
    assert '"$@"' in _fn_body(script, "run") and '"$@"' in _fn_body(script, "run_t")


def test_every_run_t_tail_is_the_code_that_follows_the_command(script):
    """Хвост печати — ровно тот код, что стоит за командой: иначе строка в журнале
    говорит одно, а делает вызов другое."""
    calls = _calls(script, "run_t")
    assert len(calls) > 20, "разбор вызовов run_t сломался"
    for no, ln in calls:
        m = re.search(r"""run_t (['"])(.+?)\1 (.*)$""", ln)
        assert m, (no, ln)
        tail, rest = m.group(2), m.group(3)
        assert tail.startswith(("2>/dev/null || ", "|| ")), (no, tail)
        cmd, sep, after = rest.partition(" " + tail)
        assert sep, f"строка {no}: за командой нет кода «{tail}»: {ln}"
        assert re.fullmatch(r"(\s*;.*|\s*;;)?", after), f"строка {no}: за хвостом ещё код: {ln}"
        assert not re.search(r"[|;&<>]", re.sub(r'"[^"]*"', "", cmd)), f"строка {no}: в команде снова код оболочки: {ln}"


def test_every_show_is_followed_by_its_code_behind_the_plan_check(script):
    """`show` вне помощников — только перед явным кодом по месту, и тот не
    исполняется в режиме показа (прежний `run` в плане только печатал)."""
    code = _code(script)
    shows = [i for i, (_, ln) in enumerate(code) if re.match(r'\s*show "', ln)]
    assert len(shows) >= 10, "разбор show сломался"
    for i in shows:
        no, nxt = code[i + 1]
        assert nxt.lstrip().startswith(PLAN_GUARD), f"строка {no}: за show нет кода под проверкой режима: {nxt}"


def _prog(script: str, mode: str, body: str) -> str:
    return "set -e\n" + _helpers(script) + f"MODE={mode}\n" + body


def test_a_value_with_shell_syntax_reaches_the_program_as_one_word(script, tmp_path):
    hit = tmp_path / "hit"
    body = (f"cd '{tmp_path}'\n"
            "v1='a; touch hit'; v2='$(touch hit)'; v3=\"b' c\"\n"
            "run printf '[%s]' \"$v1\" \"$v2\" \"$v3\"\n")
    r = _sh(_prog(script, "apply", body))
    assert r.returncode == 0, r.stderr
    assert r.stdout == "  $ printf [%s] a; touch hit $(touch hit) b' c\n[a; touch hit][$(touch hit)][b' c]", r.stdout
    assert not hit.exists(), "значение стало командой"


def test_plan_prints_and_runs_nothing(script, tmp_path):
    f = tmp_path / "made"
    body = (f"run touch '{f}'\n"
            f"run_t '2>/dev/null || true' touch '{f}' 2>/dev/null || true\n"
            f"show \"touch {f} > x\"\n" + PLAN_GUARD + f"touch '{f}'\n")
    r = _sh(_prog(script, "plan", body))
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [f"  would: touch {f}", f"  would: touch {f} 2>/dev/null || true",
                                     f"  would: touch {f} > x"]
    assert not f.exists()


def test_a_failing_command_stops_the_run_with_its_code_and_a_tail_swallows_it(script):
    stopped = _sh(_prog(script, "apply", "run sh -c 'exit 3'\necho after\n"), path="/usr/bin:/bin")
    assert stopped.returncode == 3 and "after" not in stopped.stdout, stopped
    cond = _sh(_prog(script, "apply", "if run false; then echo yes; else echo no=$?; fi\n"))
    assert cond.returncode == 0 and cond.stdout.splitlines()[-1] == "no=1", cond
    swallowed = _sh(_prog(script, "apply",
                          "run_t '2>/dev/null || true' ls /nonexistent-dir 2>/dev/null || true\necho after\n"))
    assert swallowed.returncode == 0 and swallowed.stderr == "", swallowed
    assert swallowed.stdout.splitlines() == ["  $ ls /nonexistent-dir 2>/dev/null || true", "after"]


def test_nft_table_names_go_as_two_words(script, tmp_path):
    """Имена таблиц nft — «inet имя»: без кавычек, как их делила прежняя строка."""
    for var in ("GUARD_TABLE", "JOIN_TABLE", "LAN_TABLE"):
        assert re.search(rf'^{var}="inet \w+"', script, re.M), var
        uses = [ln for _, ln in _calls(script, "run") + _calls(script, "run_t") if var in ln]
        assert uses and all(f'"${var}"' not in ln for ln in uses), (var, uses)
