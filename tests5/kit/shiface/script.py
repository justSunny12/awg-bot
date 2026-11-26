"""Разбор скрипта поставки текстом, без запуска: лёгкий лексер sh на «код» (без
комментариев, тел heredoc в кавычках и содержимого строк в одинарных кавычках) и «полный
текст» (то же, но строки в одинарных кавычках на месте); что скрипт принимает (режимы,
окружение) и чем отвечает (коды выхода, итоговые слова)."""
from __future__ import annotations

import importlib
import re
import typing
from dataclasses import dataclass, field

# корень — атрибутом пакета, а не своим именем: проба подменяет `tests5.kit.shiface.ROOT`
import tests5.kit.shiface as _pkg

# переменные оболочки и системы: их читает любой скрипт, интерфейсом поставки они не являются
SHELL_VARS = frozenset({
    "PATH", "HOME", "IFS", "PWD", "OLDPWD", "EUID", "UID", "PPID", "LINENO", "OPTARG", "OPTIND", "RANDOM",
    "BASH_SOURCE", "BASH_VERSION", "BASH_REMATCH", "PIPESTATUS", "FUNCNAME", "HOSTNAME", "SECONDS", "SHELL",
    "TERM", "LANG", "LC_ALL", "USER", "REPLY", "TMPDIR", "_",
})
NAME = r"[A-Za-z_][A-Za-z0-9_]*"
UPPER = r"[A-Z_][A-Z0-9_]*"


# ── лексер sh ────────────────────────────────────────────────────────────────

_HEREDOC = re.compile(r"<<(-?)\s*(\\?)(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\3")


@dataclass
class Views:
    code: str          # без комментариев, quoted-heredoc и содержимого '…'
    full: str          # без комментариев и quoted-heredoc; '…' на месте
    bare: str          # как `code`, и без содержимого "…" (кроме `$( )` внутри): только команды
    heredocs: dict[str, str] = field(default_factory=dict)   # метка heredoc в кавычках → тело


def lex(text: str) -> Views:
    """Строка за строкой: состояние кавычек переживает перевод строки; heredoc
    начинается со следующей строки после своей метки. Тела heredoc в кавычках
    (`<<'EOF'`, `<<"EOF"`, `<<\\EOF`) из всех видов убираются (их оболочка не
    раскрывает — это чужой текст: помощник, программа Python, юнит), тела без
    кавычек остаются как текст в двойных кавычках."""
    views: dict[str, list[str]] = {"code": [], "full": [], "bare": []}
    heredocs: dict[str, str] = {}
    lines = text.split("\n")
    stack: list[str] = ["n"]          # n — обычный текст, d — "…", s — '…', p — $( ) внутри "…"
    pending: list[tuple[str, bool, bool]] = []   # (метка, в кавычках, <<-)
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        out: dict[str, list[str]] = {"code": [], "full": [], "bare": []}

        def put(chunk: str, kind: str) -> None:
            # kind: c — команда, d — внутри "…", s — внутри '…'
            out["full"].append(chunk)
            out["code"].append(" " * len(chunk) if kind == "s" else chunk)
            out["bare"].append(" " * len(chunk) if kind in ("s", "d") else chunk)

        j = 0
        n = len(line)
        while j < n:
            ch = line[j]
            top = stack[-1]
            if top == "s":
                if ch == "'":
                    stack.pop()
                    put(ch, "c")
                else:
                    put(ch, "s")
                j += 1
                continue
            kind = "d" if top == "d" else "c"
            if ch == "\\" and j + 1 < n:
                put(line[j:j + 2], kind)
                j += 2
                continue
            if top in ("n", "p"):
                if ch == "#" and (j == 0 or line[j - 1] in " \t;&|()"):
                    break                                   # комментарий до конца строки
                if ch == "'":
                    stack.append("s")
                elif ch == '"':
                    stack.append("d")
                elif top == "p" and ch == ")":
                    stack.pop()
                elif top == "p" and ch == "(":
                    stack.append("p")
                elif ch == "<" and line.startswith("<<", j) and not line.startswith("<<<", j):
                    m = _HEREDOC.match(line, j)
                    if m:
                        pending.append((m.group(4), bool(m.group(2) or m.group(3)), m.group(1) == "-"))
                        put(m.group(0), "c")
                        j = m.end()
                        continue
            elif top == "d":
                if ch == '"':
                    stack.pop()
                    kind = "c"
                elif ch == "$" and line.startswith("$(", j):
                    stack.append("p")
                    put("$(", "c")
                    j += 2
                    continue
            put(ch, kind)
            j += 1
        for key in views:
            views[key].append("".join(out[key]))
        # тела heredoc, начатых этой строкой
        for tag, quoted, dash in pending:
            body: list[str] = []
            while i < len(lines):
                ln = lines[i]
                i += 1
                if (ln.lstrip("\t") if dash else ln) == tag:
                    break
                body.append(ln)
            if quoted:
                heredocs[tag] = "\n".join(body)
                for key in views:
                    views[key].extend([""] * (len(body) + 1))
            else:
                # раскрывается: как текст в двойных кавычках (комментариев в нём нет)
                views["code"].extend(body + [""])
                views["full"].extend(body + [""])
                views["bare"].extend([""] * (len(body) + 1))
        pending = []
    return Views("\n".join(views["code"]), "\n".join(views["full"]), "\n".join(views["bare"]), heredocs)


# ── интерфейс скрипта ────────────────────────────────────────────────────────

def dispatch_modes(code: str, subject: str) -> set[str]:
    """Режимы: образцы ветвей верхнего уровня каждого `case <subject> in`,
    начатого с первого столбца, и сравнения `[ <subject> = "X" ]`/`[[ … == … ]]`.
    Ветвь `*` — отказ, не режим; пустая строка (`""`) — запуск без аргумента."""
    modes: set[str] = set()
    head = re.compile(r"^case\s+" + re.escape(subject) + r"\s+in\b(.*)$")
    lines = code.split("\n")
    for k, line in enumerate(lines):
        m = head.match(line)
        if not m:
            continue
        modes |= _case_patterns([m.group(1)] + lines[k + 1:])
    cmp = re.compile(re.escape(subject) + r"\s+==?\s+\"([^\"]*)\"")
    modes |= set(cmp.findall(code))
    return modes


_TOKEN = re.compile(r"\bcase\b|\besac\b|;;&?|;&|\)")


def _case_patterns(lines: list[str]) -> set[str]:
    out: set[str] = set()
    depth = 1
    expect = True
    for line in lines:
        pos = 0
        while True:
            if depth == 1 and expect:
                rest = line[pos:]
                if not rest.strip():
                    break
                if re.match(r"\s*esac\b", rest):
                    return out
                close = rest.find(")")
                if close < 0:
                    break
                pat = rest[:close].strip()
                if pat.startswith("esac"):
                    return out
                pat = pat.lstrip("(").strip()
                for alt in pat.split("|"):
                    alt = alt.strip()
                    if alt in ('""', "''"):
                        out.add("")
                    elif alt != "*":
                        out.add(alt.strip("\"'"))
                expect = False
                pos += close + 1
                continue
            m = _TOKEN.search(line, pos)
            if not m:
                break
            tok = m.group(0)
            pos = m.end()
            if tok == "case":
                depth += 1
            elif tok == "esac":
                depth -= 1
                if depth == 0:
                    return out
            elif tok.startswith(";") and depth == 1:
                expect = True
    return out


# присваивание себе с умолчанием из окружения: `X="${X:-…}"`, `X=${X-…}`; и `: "${X:=…}"`
_SELF_DEFAULT = re.compile(r"(?:^|[\s;&|(!{`])(?:export\s+|local\s+|readonly\s+)?(" + UPPER + r")=\"?\$\{\1:?[-=]", re.M)
_COLON_DEFAULT = re.compile(r"\$\{(" + UPPER + r"):?=")
_REF = re.compile(r"\$\{?(" + UPPER + r")")
_ASSIGN = re.compile(r"(?:^|[\s;&|(!{`])(?:export\s+|local\s+|readonly\s+)?(" + UPPER + r")\+?=", re.M)
_FOR_READ = re.compile(r"\b(?:for|read(?:\s+-[a-z]+)*)\s+((?:" + UPPER + r"\s*)+)")
_PY_ENV = re.compile(r"""environ(?:\.get)?\s*[\[(]\s*["'](""" + UPPER + r""")["']""")


def env_reads(views: Views) -> set[str]:
    """Переменные окружения, которые скрипт читает: присвоенные себе с умолчанием
    (`X="${X:-…}"`, `X="${X-…}"`, `: "${X:=…}"`) и названные без присваивания в
    самом скрипте; сверх них — `os.environ` встроенного Python (его окружение —
    окружение скрипта). `${X:?}`/`${X:-}` у переменной, которую скрипт присваивает
    сам, — сторож пустоты, а не вход. Переменные оболочки (`SHELL_VARS`) — не
    интерфейс. Чтения по имени из строки (`eval "…\\$$v"`) разбор не видит."""
    code = views.code
    names = set(_SELF_DEFAULT.findall(code)) | set(_COLON_DEFAULT.findall(code))
    first_set: dict[str, int] = {}          # конец первого присваивания: до `;` или конца строки
    bare = views.bare
    for m in _ASSIGN.finditer(bare):
        if m.group(1) not in first_set:
            ends = [e for e in (code.find("\n", m.end()), code.find(";", m.end())) if e >= 0]
            first_set[m.group(1)] = min(ends) if ends else len(code)
    for m in _FOR_READ.finditer(bare):
        for n in m.group(1).split():
            first_set.setdefault(n, m.start())
    first_read: dict[str, int] = {}
    bodies = _function_bodies(code)
    for m in _REF.finditer(code):
        name = m.group(1)
        if any(a <= m.start() < b for a, b in bodies):
            # тело функции исполняется позже, чем стоит в тексте: порядок там не в счёт
            first_read.setdefault(name, len(code) + 1)
        else:
            first_read[name] = min(first_read.get(name, m.start()), m.start())
    # прочитана раньше, чем присвоена (в том числе в самом первом присваивании: `X="$(… "${X:-}" …)"`), или не присвоена вовсе
    names |= {n for n, at in first_read.items() if n not in first_set or at < first_set[n]}
    names |= set(_PY_ENV.findall(views.full))
    return names - SHELL_VARS


_FUNC = re.compile(r"^\s*(?:function\s+)?" + NAME + r"\s*\(\)\s*\{(.*)$")


def _function_bodies(code: str) -> list[tuple[int, int]]:
    """Отрезки текста тел функций: однострочная — до конца строки, иначе — до
    строки `}` в первом столбце."""
    spans: list[tuple[int, int]] = []
    lines = code.split("\n")
    offs = [0]
    for ln in lines:
        offs.append(offs[-1] + len(ln) + 1)
    k = 0
    while k < len(lines):
        m = _FUNC.match(lines[k])
        if not m:
            k += 1
            continue
        if m.group(1).rstrip().endswith("}"):
            spans.append((offs[k], offs[k + 1]))
            k += 1
            continue
        end = k + 1
        while end < len(lines) and not re.match(r"^\}\s*(?:#.*)?$", lines[end]):
            end += 1
        spans.append((offs[k], offs[min(end + 1, len(lines))]))
        k = end + 1
    return spans


_EXIT = re.compile(r"\bexit\s+(\d+)\b")
_EXIT_VAR = re.compile(r"\bexit\s+\"?\$\{?(" + NAME + r"|\?)\}?\"?")


_TRAP = re.compile(r"\btrap\s+'([^']*)'")


def exits(views: Views) -> tuple[set[str], set[str]]:
    """Коды выхода литералами (`exit N`, и в строках ловушек `trap 'exit N'`) и
    выходы с кодом из переменной (`exit "$rc"` — имя). `exit` внутри '…' (программа
    awk) — код той программы, не скрипта."""
    text = views.code + "\n" + "\n".join(_TRAP.findall(views.full))
    return set(_EXIT.findall(text)), set(_EXIT_VAR.findall(text))


_RESULT = re.compile(r"\b(?:echo|say|printf)\s+(?:-[a-z]+\s+)?[\"']([a-z][a-z0-9-]*): ([^\"'\s]*)")
_WORD = re.compile(r"[a-z][a-z0-9-]*")


def results(views: Views) -> dict[str, set[str]]:
    """Итоговые строки: вывод вида `слово: значение` (латиница в нижнем регистре) —
    по последней такой строке вызывающий судит об исходе. Значение — литерал
    (`ok`, `staged`) или «…», если оно не литерал (переменная, подстановка, текст)."""
    out: dict[str, set[str]] = {}
    for word, value in _RESULT.findall(views.full):
        out.setdefault(word, set()).add(value if _WORD.fullmatch(value) else "…")
    return out


def how_words(ref: str) -> set[str]:
    """`модуль:ИМЯ` — образец итога вида `^(a|b): (.+)$` → слова a, b."""
    mod_name, attr = ref.split(":")
    pattern = getattr(importlib.import_module(mod_name), attr).pattern
    m = re.match(r"\^\(([a-z|-]+)\): ", pattern)
    assert m, f"{ref}: образец итога не вида ^(слово|…): — {pattern!r}"
    return set(m.group(1).split("|"))


_UNIT_EXEC = re.compile(r"^Exec(?:Start|Stop)(?:Pre|Post)?=-?(?:/bin/sh -c ')?\$\{?(" + UPPER + r")\}?\s+(--[a-z][a-z0-9-]*)",
                        re.M)


def unit_modes(text: str) -> set[str]:
    """Режимы, которые зовут юниты, написанные самим скриптом: строки
    `ExecStart=`/`ExecStop=` с путём скрипта переменной (`$SELF`, `$SELF_PATH`…)."""
    return {m.group(2) for m in _UNIT_EXEC.finditer(text)}


def script_text(spec: dict[str, typing.Any]) -> str:
    """Текст скрипта: файл поставки или тело heredoc в другом скрипте (помощники
    локальной сети шлюза кладёт генератор обвязки)."""
    src: str = (_pkg.ROOT / spec["source"]).read_text(encoding="utf-8")
    tag = spec.get("heredoc")
    if not tag:
        return src
    got = lex(src).heredocs.get(tag)
    assert got is not None, f"{spec['source']}: нет heredoc {tag}"
    return got

