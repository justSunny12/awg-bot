"""Сторож кодов причин в скриптах поставки, которые запускает служба хоста.

Служба хоста узнаёт причину отказа скрипта только по коду в скобках (`ОШИБКА[код]`, предупреждение —
`ВНИМАНИЕ[код]` / `![код]`, разбор — `core/os/scriptout.py`); строка без кода или с кодом вне перечня
`core/model.py::Why`/`Warn` доходит до бота как `unknown` — общими словами вместо своих. Поэтому в каждом
файле из `SCRIPTS`:
- слово `ОШИБКА`/`ВНИМАНИЕ` (и прежнее «СТОП:») стоит только с кодом в скобках;
- у помощников `die`, `reload_fail` (причина) и `warn` (предупреждение) первым аргументом — код;
- вывод, за которым скрипт отказывает, несёт код. Отказ — `exit`/`return` с ненулевым числом или с переменной,
  либо отметка `rc=1` (`set_rc=1`), по которой скрипт выйдет позже. Вывод — `echo`/`say`/`printf`/`log` в начале
  команды (после `;`, `|`, `&`, `{`, `)`, `then`, `else`, `do`) и тело `cat <<МЕТКА` на экран; уборка между выводом
  и отказом (`rollback`, `rm`) вывод не отменяет. Ветки `then …`/`else …` судятся каждая сама;
- `return N` (N — одна цифра) на своей строке судится по выводу своей составной команды: строки на её отступе
  и ветки вложенных `if/else/fi` — каждая ветка сама (причина, затем отметка состояния и `return 1`). Пустой
  вывод — ответ функции-проверки, не отказ;
- выход с отказом без единой строки вывода перед ним (`awk справка; exit 2`, голый `exit 1`) — тоже дыра:
  причину назвать нечем. `шаг || exit 1` не судится — причину печатает сам шаг;
- каждый код — из своего перечня.
Помощники локальной сети шлюза (`awg-lan-*.sh`) лежат в `routing-gw-setup.sh` heredoc-ами и судятся как
его строки.

Обратная сторона: у каждого слова `Why`/`Warn` есть источник — его печатает один из скриптов `SCRIPTS` или
называет литералом служба хоста (`awgbot/core/**`: первый аргумент `refused(…)`/`_Stop(…)`, значение `why=`,
выражение с типом `Why`/`Warn`). Слово без источника обещает агенту и боту исход, которого не бывает.

Цена ошибки: новая ветка отказа без кода молча превращает «линк не поднялся, прежнее возвращено» или
«dnsmasq отверг конфиг» у бота в «скрипт обвязки отказал», а агент, решающий по коду (что осталось на
хосте), идёт по ветке «не узнать».
"""
from __future__ import annotations

import ast
import re
from typing import get_args

import pytest

from awgbot.core.model import Warn, Why
from tests5.kit.arch import PKG, ROOT, parsed

# Скрипт сюда — одной строкой: дальше сторож судит его теми же правилами.
SCRIPTS = (
    "routing-link-setup.sh", "routing-host-setup.sh", "awg-server-init.sh", "awg-resolver-setup.sh",
    "awg-admin-dns-setup.sh", "awg-kernel-install.sh", "routing-gw-setup.sh",
    # часть скрипта резолвера пользователей (порт 53, снос системной службы): его отказы печатает она
    "lib/dnsport.sh",
)
# Вывод перед ненулевым выходом, который не отказ (начало строки; запись — с доводом):
NOT_REFUSAL = {
    # `status` ядра отвечает «расходится с манифестом» кодом 3 — это ответ на вопрос, а не причина.
    "awg-kernel-install.sh": ("итог              :",),
    # Слово итога аплинка внутри `if ! uplink_install …; then`: причину с кодом уже напечатала сама
    # установка, `uplink: refused` — итог для службы хоста («на диске ничего не менялось»), не причина.
    "routing-gw-setup.sh": ('[ "$UPLINK_STATE" = "refused" ] && say "uplink: refused"',),
}
# Вызовы службы хоста, чей первый аргумент — код исхода: `scriptout.refused(код, …)`, остановка задания
# порта sshd `_Stop(код, …)`.
HOST_NAMERS = ("refused", "_Stop")

WHYS = frozenset(get_args(Why))
WARNS = frozenset(get_args(Warn))
# `lan_fail` шлюза печатает `ОШИБКА[$1]` и запоминает код для файла итога — тот же помощник с кодом.
HELPERS = {"die": WHYS, "reload_fail": WHYS, "warn": WARNS, "lan_fail": WHYS}

_CODED = re.compile(r"(ОШИБКА|ВНИМАНИЕ|!)\[([^\]]*)\]")
_BARE = re.compile(r"ОШИБКА(?!\[)|ВНИМАНИЕ(?!\[)|СТОП:")
_CALL = re.compile(r"(?:^|[\s;&|{(])(die|warn|reload_fail|lan_fail)(?=[\s;)}]|$)\s*([^\s;)}]*)")
_DEF = re.compile(r"^\s*(die|warn|reload_fail|lan_fail)\s*\(\)")
_OUT = re.compile(r"(?:^\s*|[|&{;)]\s*|\b(?:then|else|do)\s+)(?:echo|say|printf|log)\b")
_BRANCH = re.compile(r"^\s*(?:[^#]*;\s*)?(?:then|else)\s+(?:echo|say|printf|log)\b")
_FAIL = re.compile(r"\b(?:exit|return)\s+(?:[1-9]|\"?\$)|(?:^|[\s;{])[a-z_]*rc=[1-9]")
_BARE_FAIL = re.compile(r"^\s*(?:exit|return)\s+(?:[1-9]|\"?\$)|^\s*[a-z_]*rc=[1-9]")
_NUMERIC = re.compile(r"\b(?:exit|return)\s+[1-9]")
_EXIT_OR_RC = re.compile(r"\bexit\s+(?:[1-9]|\"?\$)|(?:^|[\s;{])[a-z_]*rc=[1-9]")
_SUCCESS = re.compile(r"\b(?:return|exit)\s+0\b")
_OWN_RETURN = re.compile(r"^\s*return\s+[1-9]\b\s*$")
_GUARDED = re.compile(r"(?:\|\||&&)\s*(?:\{\s*)?(?:exit|return)\b")
_HEREDOC = re.compile(r"<<-?\s*'?\"?([A-Za-z_]+)")
_SCREEN_CAT = re.compile(r"^\s*(?:[^#]*[;{]\s*)?cat\s*(?:>&2\s*)?<<")
_BOUNDARY = re.compile(r"^\s*(?:fi|done|esac|;;|\}|else|elif\b.*|if\b.*|while\b.*|for\b.*|case\b.*|[^#]*\(\)\s*\{)\s*$")
_WORD = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _outside(line: str, stack: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    """Строка без текста в кавычках и подстановках `$(…)` и без хвостового комментария; кавычка или
    подстановка может тянуться через строки (многострочная программа awk): `exit 1` внутри awk или
    `trap 'exit 143'` — не выход скрипта."""
    out: list[str] = []
    st = list(stack)
    i = 0
    while i < len(line):
        ch, top = line[i], (st[-1] if st else "")
        if top == "'":
            if ch == "'":
                st.pop()
        elif top == '"':
            if ch == "\\":
                i += 1
            elif line.startswith("$(", i):
                st.append("(")
                i += 1
            elif ch == '"':
                st.pop()
        else:                                     # код: верхний уровень или внутри `$(…)`
            depth = len(st)
            if ch == "#" and (i == 0 or line[i - 1].isspace()):
                break
            if ch == "\\":
                i += 1
            elif ch in "'\"":
                st.append(ch)
            elif line.startswith("$(", i):
                st.append("(")
                i += 1
            elif ch == "(" and top == "(":
                st.append("(")
            elif ch == ")" and top == "(":
                st.pop()
            if not st and not depth:
                out.append(ch if len(st) == depth else "Q")
            elif not depth and len(st) == 1:
                out.append("Q")                   # открылась кавычка или подстановка верхнего уровня
        i += 1
    return "".join(out), tuple(st)


def _shown(code: str) -> bool:
    """Вывод человеку: команда вывода, которая не уходит в канал (`printf … | grep`) и не в файл (`> "$f"`)."""
    for m in _OUT.finditer(code):
        rest = re.split(r";|&&|\|\||\}", code[m.end():], maxsplit=1)[0]
        if not re.search(r"(?<!\|)\|(?!\|)|(?<![>&\d])>(?!&)", rest):
            return True
    return False


def _coded(line: str) -> bool:
    return any((w == "ОШИБКА" and c in WHYS) or (w != "ОШИБКА" and c in WARNS) for w, c in _CODED.findall(line))


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _return_groups(hist: list[tuple[int, str, str, bool]], at: int) -> list[list[tuple[int, str]]]:
    """Вывод составной команды перед `return N` с отступом `at`: строки на этом отступе — одна группа,
    строки вложенных команд — по группе на ветку (между строками `if`/`else`/`fi` глубже `at`). Вверх — до
    первой строки мельче `at` (заголовок команды или функции)."""
    direct: list[tuple[int, str]] = []
    nested: list[list[tuple[int, str]]] = [[]]
    for n, line, code, shown in reversed(hist):
        depth = _indent(line)
        if depth < at:
            break
        if _BOUNDARY.match(code):
            nested.append([])
        elif shown and not _SUCCESS.search(code):   # `{ printf ответ; return 0; }` — ответ, не причина
            (direct if depth == at else nested[-1]).append((n, line))
    return [g for g in (direct, *nested) if g]


def scan(name: str, src: str) -> tuple[list[tuple[int, str]], int]:
    """Расхождения файла `(строка, что)` и число мест причин, которые сторож увидел (не пуст — смотрит туда)."""
    out: list[tuple[int, str]] = []
    seen = 0
    block: list[tuple[int, str]] = []
    body: str | None = None           # внутри определения помощника: пересылка `"$1"` законна
    screen: str | None = None         # метка тела `cat <<МЕТКА` на экран: строки тела — вывод
    skip = NOT_REFUSAL.get(name, ())
    quote: tuple[str, ...] = ()
    guard_if = False                  # внутри `if ! шаг; then`: причину напечатал шаг
    cont: list[tuple[int, str]] = []  # строки команды, продолженной `\` в конце: одна команда с текущей
    hist: list[tuple[int, str, str, bool]] = []   # непустые строки кода: (номер, строка, код, вывод)
    for n, line in enumerate(src.splitlines(), 1):
        text = line.strip()
        if screen is not None:
            if text == screen:
                screen = None
            else:
                block.append((n, line))
                hist.append((n, line, "", True))
                for m in _BARE.finditer(line):
                    out.append((n, f"«{m.group(0)}» без кода в скобках"))
            continue
        if not quote and text.startswith("#"):
            continue
        code, quote = _outside(line, quote)
        d = _DEF.match(line)
        if d:
            body = d.group(1) if not text.endswith("}") else None
            if not _CODED.search(line) and d.group(1) != "reload_fail":
                out.append((n, f"помощник {d.group(1)} печатает без кода"))
            seen += 1
            block = []
            continue
        if body is not None and text == "}":
            body = None
        for m in _BARE.finditer(line):
            out.append((n, f"«{m.group(0)}» без кода в скобках"))
        for word, named in _CODED.findall(line):
            seen += 1
            listed = WHYS if word == "ОШИБКА" else WARNS
            if named not in listed:
                out.append((n, f"код {named!r} вне перечня {'Why' if word == 'ОШИБКА' else 'Warn'}"))
        for helper, arg in _CALL.findall(line):
            seen += 1
            if body is not None and arg == '"$1"':
                continue
            if not _WORD.fullmatch(arg):
                out.append((n, f"{helper} без кода первым аргументом"))
            elif arg not in HELPERS[helper]:
                out.append((n, f"{helper} с кодом {arg!r} вне перечня"))
        is_out = _shown(code)
        if text:
            hist.append((n, line, code, is_out))
        joined = cont + [(n, line)]
        cont = joined if code.rstrip().endswith("\\") else []
        if _SCREEN_CAT.search(code) and (h := _HEREDOC.search(line)):
            screen = h.group(1)
            block.append((n, line))
            continue
        if _FAIL.search(code) and not _CALL.search(code):
            if is_out:
                said = joined
            elif not _EXIT_OR_RC.search(code):
                said = None                   # `return 1` без вывода — ответ функции-проверки, не отказ
                if _OWN_RETURN.match(code):
                    groups = [[(k, s) for k, s in g if not any(s.strip().startswith(p) for p in skip)]
                              for g in _return_groups(hist[:-1], _indent(line))]
                    seen += any(groups)
                    for g in groups:
                        out += [(k, "строка причины перед отказом без кода") for k, s in g
                                if _BRANCH.search(s) and not _coded(s)]
                        rest = [(k, s) for k, s in g if not _BRANCH.search(s)]
                        if rest and not any(_coded(s) for _, s in rest):
                            out += [(k, "строка причины перед отказом без кода") for k, _ in rest]
            elif _BARE_FAIL.search(code):
                said = None if (guard_if and not block) else block
            elif _GUARDED.search(code):
                said = None
            else:
                said = []                     # `awk справка; exit 2` — команда без вывода и выход
            if said is not None:
                told = bool(said)
                said = [(k, s) for k, s in said if not any(s.strip().startswith(p) or f"'{p}" in s for p in skip)]
                seen += 1
                branches = [(k, s) for k, s in said if _BRANCH.search(s)]
                rest = [(k, s) for k, s in said if not _BRANCH.search(s)]
                out += [(k, "строка причины перед отказом без кода") for k, s in branches if not _coded(s)]
                if rest and not any(_coded(s) for _, s in rest):
                    out += [(k, "строка причины перед отказом без кода") for k, _ in rest]
                # `exit $rc` — итог отметок `rc=1` выше, их строки уже судились
                if not told and _NUMERIC.search(code):
                    out.append((n, "отказ без строки причины"))
            block = []
            continue
        if is_out:
            block.append((n, line))
        elif _BOUNDARY.match(code) or not text:
            block = []
            if _BOUNDARY.match(code):
                guard_if = bool(re.match(r"\s*if\s+!\s", code)) or (guard_if and code.strip() not in ("fi", "}"))
    return out, seen


def gaps(name: str, src: str) -> tuple[list[str], int]:
    found, seen = scan(name, src)
    return [f"{name}:{n}: {what}" for n, what in found], seen


def _src(name: str) -> str:
    return (ROOT / "install" / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", SCRIPTS)
def test_every_reason_line_of_the_script_carries_a_listed_code(name):
    bad, seen = gaps(name, _src(name))
    assert seen, f"{name}: сторож не увидел ни одной строки причины — смотрит не туда"
    assert not bad, "строки причин без кода из перечня:\n" + "\n".join(bad)


def _first_coded(src: str):
    for line in src.splitlines():
        if line.strip().startswith("#") or _DEF.match(line):
            continue
        m = re.search(r"ОШИБКА\[[a-z][a-z0-9_]*\]", line)
        if m:
            return line, m.group(0), None
        c = re.search(r"\b(die|reload_fail|warn) [a-z][a-z0-9_]* ", line)
        if c:
            return line, c.group(0), c.group(1)
    raise AssertionError("в файле нет строки причины с кодом")


def _without_code(src: str) -> str:
    """Подложенный случай: у первой строки причины код снят."""
    line, found, helper = _first_coded(src)
    return src.replace(line, line.replace(found, f"{helper} " if helper else "ОШИБКА", 1), 1)


def _foreign_code(src: str) -> str:
    """Подложенный случай: код первой строки причины заменён словом вне перечня."""
    line, found, helper = _first_coded(src)
    return src.replace(line, line.replace(found, f"{helper} zz_unlisted " if helper else "ОШИБКА[zz_unlisted]", 1), 1)


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_reason_line_without_its_code_is_caught(name):
    bad, _ = gaps(name, _without_code(_src(name)))
    assert any("без кода" in b for b in bad), bad


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_code_outside_the_lists_is_caught(name):
    bad, _ = gaps(name, _foreign_code(_src(name)))
    assert any("zz_unlisted" in b for b in bad), bad


@pytest.mark.parametrize("name, coded", [
    ("routing-link-setup.sh", '*) echo "ОШИБКА[usage]: неизвестный аргумент: $1" >&2; exit 2 ;;'),
    ("routing-host-setup.sh", '*) echo "ОШИБКА[usage]: неизвестный аргумент: $1" >&2; exit 2 ;;'),
])
def test_the_unknown_argument_branch_without_its_code_is_caught(name, coded):
    src = _src(name)
    assert src.count(coded) == 1, "ветка неизвестного аргумента ушла — сторожу нечего подкладывать"
    bad, _ = gaps(name, src.replace(coded, coded.replace("ОШИБКА[usage]: ", ""), 1))
    assert any("перед отказом без кода" in b for b in bad), bad


PLANTED = [
    ('[ "$(id -u)" = "0" ] || { echo "нужен root"; exit 1; }\n', 1),
    ('if x; then\n    say "порт занят."\n    say "Кто держит: ss"\n    exit 1\nfi\n', 2),
    ('    echo "нет значения: $1" \\\n         "(руками — из env)" >&2\n    exit 3\n', 1),
    ('case "$1" in\n    *) echo "неизвестный аргумент: $1" >&2; exit 2 ;;\nesac\n', 2),
    ('if busy; then echo "обновление уже идёт" >&2; exit 75; fi\n', 1),
    ('if a; then echo "ОШИБКА[usage]: x" >&2\nelse echo "фид не скачался" >&2; fi\nrc=1\n', 2),
    ('[ -f x ] || { log "нет манифеста"; exit 1; }\n', 1),
    ('echo "dnsmasq не поднялся — откатываю" >&2\nrollback\nsystemctl restart dnsmasq || true\nexit 1\n', 1),
    ('mv a b || { echo "исходник не сохранён" >&2; rc=1; }\n', 1),
    ('echo "набор не тронут" >&2\nset_rc=1\n', 1),
    ('rc=0\nstep || { echo "подсети: nft отклонил набор" >&2; rc=1; }\nexit $rc\n', 2),
    ('cat >&2 <<EOF\nдва адреса — нужен один\nEOF\nexit 2\n', 2),
    ("    *)\n        awk 'NR>1 && !/^#/{exit} NR>1' \"$0\"; exit 2 ;;\n", 2),
    ('do_it\nexit 1\n', 2),
]


@pytest.mark.parametrize("src, line", PLANTED)
def test_planted_reason_shapes_without_a_code_are_caught(src, line):
    bad, _ = gaps("x.sh", src)
    assert any(b.startswith(f"x.sh:{line}:") and "без" in b for b in bad), bad


@pytest.mark.parametrize("src", [s for s, _ in PLANTED[:12]])
def test_the_same_shapes_with_a_code_pass(src):
    fixed = re.sub(r'(echo|say|log) "(?!ОШИБКА)', r'\1 "ОШИБКА[usage]: ', src, count=0)
    fixed = fixed.replace("<<EOF\n", "<<EOF\nОШИБКА[usage]: ")
    bad, _ = gaps("x.sh", fixed)
    assert not bad, (fixed, bad)


@pytest.mark.parametrize("src, gap", [
    ('say "СТОП: юнита нет"\n', "«СТОП:» без кода"),
    ('say "ВНИМАНИЕ: прежний не снят"\n', "«ВНИМАНИЕ» без кода"),
    ('warn dkms_gone "не снят"\n', "вне перечня"),
    ('die "$1"\n', "без кода первым аргументом"),
    ("die() { printf '[x:ОШИБКА] %s\\n' \"$*\" >&2; exit 1; }\n", "печатает без кода"),
])
def test_planted_helper_and_word_shapes_are_caught(src, gap):
    bad, _ = gaps("x.sh", src)
    assert any(gap in b for b in bad), bad


def test_forwarding_inside_a_helper_a_status_verdict_and_a_guarded_exit_pass():
    src = ("reload_fail() {\n    local i\n    die \"$1\" \"$2\"\n}\n"
           "reload_fail module_busy \"занят\"\n"
           "printf 'итог              : РАСХОДИТСЯ с манифестом\\n'; exit 3\n"
           "say \"Параметры:\"\n"
           "dns_table_apply || exit 1\n"
           "rc=0\nstep || { echo \"ОШИБКА[usage]: x\"; rc=1; }\nexit $rc\n")
    bad, seen = gaps("awg-kernel-install.sh", src)
    assert not bad and seen, bad


# Отказы установки аплинка: причина, отметка состояния и `return 1` на своей строке; две последние — внутри
# вложенных `if/fi` ветки «новый не поднялся».
@pytest.mark.parametrize("code", ["uplink_backup", "uplink_write", "uplink_down_reverted", "uplink_prev_lost"])
def test_a_reason_before_a_return_on_its_own_line_without_its_code_is_caught(code):
    lines = _src("routing-gw-setup.sh").splitlines()
    start = next(i for i, s in enumerate(lines) if re.match(r"\s*uplink_install\(\)", s))
    n = next(i for i in range(start, len(lines)) if f"ОШИБКА[{code}]: " in lines[i]) + 1
    lines[n - 1] = lines[n - 1].replace(f"ОШИБКА[{code}]: ", "", 1)
    bad, _ = gaps("routing-gw-setup.sh", "\n".join(lines))
    assert any(b.startswith(f"routing-gw-setup.sh:{n}:") and "без кода" in b for b in bad), bad


NESTED = ('f() {\n    if ! step; then\n        say "ОШИБКА[usage]: x"\n        if a; then\n            b\n'
          '        else\n            say "прежний не вернулся"\n        fi\n        STATE=failed\n        return 1\n'
          '    fi\n}\n')


def test_planted_returns_on_their_own_line_are_judged_by_their_block_and_its_branches():
    assert gaps("x.sh", NESTED)[0] == ["x.sh:7: строка причины перед отказом без кода"]
    coded_nested = NESTED.replace('"прежний', '"ОШИБКА[usage]: прежний')
    assert gaps("x.sh", coded_nested.replace('"ОШИБКА[usage]: x"', '"x"'))[0] == ["x.sh:3: строка причины перед отказом без кода"]
    assert gaps("x.sh", coded_nested)[0] == []


@pytest.mark.parametrize("src", [
    'f() {\n    if x; then\n        say "нет ответа"\n        return 10\n    fi\n}\n',   # код ответа, не отказ
    'f() {\n    [ -f x ] || return 1\n    if y; then\n        return 1\n    fi\n}\n',   # проверка без вывода
    'f() {\n    for p in a b; do\n        [ -f "$p" ] && { printf "%s" "$p"; return 0; }\n    done\n    return 1\n}\n',
])
def test_a_return_that_is_not_a_refusal_passes(src):
    assert gaps("x.sh", src)[0] == []


@pytest.mark.parametrize("src, gap", [
    ('lan_fail "без кода"\n', "без кода первым аргументом"),
    ('lan_fail lan_nowhere "занято"\n', "вне перечня"),
])
def test_planted_gateway_shapes_are_caught(src, gap):
    bad, _ = gaps("x.sh", src)
    assert any(gap in b for b in bad), bad


_HEREDOCS = ("LISTSEOF", "DOMEOF", "SVCEOF")


def _heredoc(src: str, marker: str) -> tuple[int, int]:
    """Номера строк (с 1) тела heredoc-помощника — между `<<'МЕТКА'` и строкой `МЕТКА`."""
    lines = src.splitlines()
    start = next(n for n, s in enumerate(lines, 1) if f"<<'{marker}'" in s)
    end = next(n for n, s in enumerate(lines, 1) if n > start and s == marker)
    return start + 1, end - 1


@pytest.mark.parametrize("marker", _HEREDOCS)
def test_a_heredoc_helper_line_without_its_code_is_caught_at_its_line(marker):
    src = _src("routing-gw-setup.sh")
    lo, hi = _heredoc(src, marker)
    lines = src.splitlines()
    n = next(i for i in range(lo, hi + 1) if re.search(r"ОШИБКА\[[a-z_]+\]", lines[i - 1]))
    lines[n - 1] = re.sub(r"ОШИБКА\[[a-z_]+\]", "ОШИБКА", lines[n - 1], count=1)
    bad, _ = gaps("routing-gw-setup.sh", "\n".join(lines))
    assert any(b.startswith(f"routing-gw-setup.sh:{n}:") and "без кода" in b for b in bad), bad


@pytest.mark.parametrize("marker", _HEREDOCS)
def test_a_new_uncoded_refusal_in_a_heredoc_helper_is_caught(marker):
    src = _src("routing-gw-setup.sh")
    lo, _ = _heredoc(src, marker)
    lines = src.splitlines()
    lines.insert(lo, '[ -w "$DUMP" ] || { echo "каталог не пишется" >&2; exit 1; }')
    bad, _ = gaps("routing-gw-setup.sh", "\n".join(lines))
    assert any(b.startswith(f"routing-gw-setup.sh:{lo + 1}:") for b in bad), bad


# ── обратная сторона: у каждого слова перечня есть источник ──────────────────


def _strings(node: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def script_said(src: str) -> set[str]:
    """Коды, которые скрипт печатает: в скобках после слова причины и первым аргументом помощника."""
    out: set[str] = set()
    for line in src.splitlines():
        if line.strip().startswith("#"):
            continue
        out |= {c for _, c in _CODED.findall(line) if _WORD.fullmatch(c)}
        out |= {a for _, a in _CALL.findall(line) if _WORD.fullmatch(a)}
    return out


def host_named(src: str) -> set[str]:
    """Коды исхода, которые служба хоста называет литералом: первый аргумент `HOST_NAMERS`, значение
    `why=` любого вызова, правая часть присваивания с типом `Why`/`Warn`. Прочие строки — не источник."""
    out: set[str] = set()
    for node in ast.walk(parsed(src)):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            if name in HOST_NAMERS and node.args:
                out |= _strings(node.args[0])
            for k in node.keywords:
                if k.arg == "why":
                    out |= _strings(k.value)
        elif (isinstance(node, ast.AnnAssign) and node.value is not None
              and isinstance(node.annotation, ast.Name) and node.annotation.id in ("Why", "Warn")):
            out |= _strings(node.value)
    return out


def _sources() -> tuple[set[str], set[str]]:
    said = set().union(*(script_said(_src(n)) for n in SCRIPTS))
    model = PKG / "core" / "model.py"
    host = set().union(*(host_named(p.read_text(encoding="utf-8")) for p in sorted((PKG / "core").rglob("*.py"))
                         if p != model and "__pycache__" not in p.parts))
    return said, host


def sourceless(listed: frozenset[str], said: set[str], host: set[str]) -> list[str]:
    return sorted(listed - said - host)


def test_every_listed_code_has_a_source():
    said, host = _sources()
    dead = sourceless(WHYS | WARNS, said, host)
    assert not dead, f"слова перечней без источника (не печатает скрипт, не называет служба хоста): {dead}"


def test_a_listed_code_without_a_source_is_caught():
    said, host = _sources()
    assert sourceless(WHYS | {"zz_nosource"}, said, host) == ["zz_nosource"]
    # код, который печатает только скрипт, пропал из скрипта — слово мёртвое
    assert sourceless(WHYS, said - {"lists_busy"}, host) == ["lists_busy"]
    assert sourceless(WARNS, said - {"fill_skipped"}, host) == ["fill_skipped"]


def test_host_names_are_raise_sites_not_any_string():
    src = ('refused("a", text=x)\nscriptout.refused("b")\nRan("refused", why="c")\n'
           'code: Why = ("d" if x else "e")\n_Stop("f", "")\nx = "g"\nlog.warning("h")\nApiError("failed", {"why": "i"})\n')
    assert host_named(src) == {"a", "b", "c", "d", "e", "f"}
