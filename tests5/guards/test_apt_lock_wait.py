"""Каждое упоминание `apt-get`/`apt` в поставке и в коде службы хоста — вызов с ожиданием замка dpkg.

На свежем хосте замок первые минуты держат плановые обновления системы (`unattended-upgrades`,
`apt-daily`); вызов без ожидания отказывает сразу — установка пакета падает, хотя через минуту
прошла бы, и развёртывание или установка останавливаются отказом пакета.

Сторож судит не «плохие формы», а всё, что называет программу: обёртка (имя в кавычках, в
переменной, в функции, полный путь) иначе прошла бы мимо. Скрипты поставки (оболочка
`awg-bot.sh` и всё под `install/`): каждое слово `apt-get`/`apt` вне комментария и вне строки
для человека (`die`/`warn`/`say`/`log`/`lan_fail`/`ok`/`confirm`) несёт
`-o DPkg::Lock::Timeout=<с>` в той же команде (до `||`, `&&`, `;`, кавычки); хвост `# …` перед
поиском опции срезается. Код (`awgbot/`): каждая строка `apt-get` (и путь на `/apt-get`) —
первым элементом литерала-списка с опцией либо команда с опцией в той же строке; иначе — форма
не разобрана. Исключения — закрытый перечень `ALLOWED` с доводом у каждого.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests5.kit.arch import parsed

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LOCK = re.compile(r"-o\s*DPkg::Lock::Timeout=[0-9]+")
# «apt/» — каталог пути (/var/lib/apt/…), не команда: состояние apt читается без замка
WORD = re.compile(r"(?<!\w)(?<!\w-)apt(?:-get)?(?![\w/-])")
# строка для человека: вхождение внутри кавычек, открытых после функции вывода
HUMAN = re.compile(r"\b(?:die|warn|say|log|lan_fail|ok|confirm)\b[^\"\n]*\"[^\"]*$")
END = re.compile(r"\|\||&&|;|\"|'|$")
TAIL_COMMENT = re.compile(r"(?<=\s)#[^\"']*$")
# (файл, строка целиком после склейки продолжений) → почему это не вызов
ALLOWED: dict[tuple[str, str], str] = {
    ("awg-bot.sh", 'command -v apt-get >/dev/null 2>&1 || die "у $PYBIN нет модуля venv (ensurepip) — поставь '
                   'python3-venv и повтори"'): "проверка, есть ли программа, — не вызов",
    ("awg-bot.sh", 'if command -v apt-get >/dev/null 2>&1 && confirm "Установить python3.12 через apt?" y; then'):
        "проверка, есть ли программа, — не вызов",
    ("install/awg-kernel-install.sh", "if ! command -v apt-get >/dev/null 2>&1; then"):
        "проверка, есть ли программа, — не вызов",
    ("awgbot/core/os/programs.py", "apt-get"): "перечень программ, которые службе хоста можно запускать, — не вызов",
}


def _scripts() -> list[Path]:
    return [ROOT / "awg-bot.sh", *sorted(p for p in (ROOT / "install").rglob("*") if p.is_file())]


def shell_misses(text: str) -> list[str]:
    """Строки скрипта (продолжения склеены), где apt назван без ожидания замка в той же команде."""
    out = []
    for raw in re.sub(r"\\\n", " ", text).splitlines():
        line = raw.strip()
        if line.startswith("#"):
            continue
        code = TAIL_COMMENT.sub("", line)
        for m in WORD.finditer(code):
            if HUMAN.search(code[:m.start()]):
                continue
            rest = code[m.end():]
            cut = END.search(rest)
            if not LOCK.search(rest[:cut.start() if cut else len(rest)]):
                out.append(line)
                break
    return out


def _docstrings(tree: ast.AST) -> set[int]:
    return {id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)}


def _apt(value: object) -> bool:
    return isinstance(value, str) and (value == "apt-get" or value.endswith("/apt-get")
                                       or re.search(r"(?<![\w-])apt-get(?![\w-])", value) is not None)


def py_misses(src: str) -> list[str]:
    """Строки `apt-get` кода, не разобранные как вызов с ожиданием замка."""
    tree = parsed(src)
    seen = _docstrings(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts and isinstance(node.elts[0], ast.Constant) \
                and _apt(node.elts[0].value) and isinstance(node.elts[0].value, str) \
                and WORD.fullmatch(node.elts[0].value.rsplit("/", 1)[-1]):
            seen.add(id(node.elts[0]))
            words = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if not LOCK.search(" ".join(words)):
                out.append(f"{node.lineno}: {words}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and _apt(node.value) and id(node) not in seen:
            value = str(node.value)
            if not (WORD.search(value.split()[0].rsplit("/", 1)[-1] if value.split() else "")
                    and len(value.split()) > 1 and not shell_misses(value)):
                out.append(f"{node.lineno}: {value}")
    return out


def _allowed(rel: str, hits: list[str]) -> list[str]:
    return [h for h in hits if (rel, h) not in ALLOWED and (rel, h.split(": ", 1)[-1]) not in ALLOWED]


def test_the_walk_sees_the_places():
    """Сторож не зелёный по пустоте: вызовы apt есть и в скриптах, и в коде."""
    assert sum(len(WORD.findall(p.read_text(encoding="utf-8", errors="replace"))) for p in _scripts()) >= 8
    assert "apt-get" in (ROOT / "awgbot" / "core" / "route" / "provision.py").read_text(encoding="utf-8")


def test_every_apt_of_the_scripts_waits_for_the_dpkg_lock():
    bad = {rel: got for p in _scripts()
           if (got := _allowed(rel := str(p.relative_to(ROOT)),
                               shell_misses(p.read_text(encoding="utf-8", errors="replace"))))}
    assert not bad, f"apt без ожидания замка dpkg: {bad}"


def test_every_apt_get_of_the_code_waits_for_the_dpkg_lock():
    bad = {rel: got for p in sorted((ROOT / "awgbot").rglob("*.py"))
           if (got := _allowed(rel := str(p.relative_to(ROOT)), py_misses(p.read_text(encoding="utf-8"))))}
    assert not bad, f"apt-get без ожидания замка dpkg: {bad}"


def test_every_exception_is_still_there():
    """Перечень исключений закрыт и не копит отжившего: каждое — в своём файле дословно."""
    for (rel, line), why in ALLOWED.items():
        assert why and line in (ROOT / rel).read_text(encoding="utf-8"), (rel, line)


@pytest.mark.parametrize("text", [
    "DEBIAN_FRONTEND=noninteractive apt-get install -y -q dnsmasq >/dev/null",
    'would "apt-get install -y dnsmasq"',
    "apt-get update -q || true",
    "apt-get install -y \\\n    dnsmasq",
    "x || apt-get remove -y foo",
    "apt install -y foo",
    "sudo apt dist-upgrade",
    'apt-get install -y foo || die pkg_install "-o DPkg::Lock::Timeout=120"',
    "apt-get -o DPkg::Options::=--force-confold install foo",
    '"apt-get" install -y foo',
    "'apt-get' install -y foo",
    'APT="apt-get -y -q"',
    "apt_get() { apt-get \"$@\"; }",
    '"${APT:-apt-get}" install foo',
    "apt-get install foo # -o DPkg::Lock::Timeout=120",
    "/usr/bin/apt-get install -y foo",
    "env DEBIAN_FRONTEND=noninteractive apt-get --fix-broken install",
    # каталог apt в пути не прячет команду рядом
    'awk 1 /var/lib/apt/extended_states && apt-get install -y foo',
    "apt install /tmp/foo.deb",
    "apt-get install ./apt/foo.deb",
])
def test_the_guard_catches_apt_without_the_wait(text):
    assert shell_misses(text), text


@pytest.mark.parametrize("text", [
    "apt-get install -y -o DPkg::Lock::Timeout=120 dnsmasq",
    "apt-get -o DPkg::Lock::Timeout=120 install foo",
    "apt-get install -y \\\n    -o DPkg::Lock::Timeout=120 \"${pkgs[@]}\"",
    'apt-get update -q -o DPkg::Lock::Timeout=120 >/dev/null 2>&1 || true',
    'would "apt-get install -y -o DPkg::Lock::Timeout=120 dnsmasq"',
    'x || die pkg_install "пакет не установился — apt-get install -y dnsmasq и повтори"',
    'say "ОШИБКА[tool_missing]: нет nft — apt install nftables"',
    "# apt-get install без замка в комментарии",
    "apt-cache show dnsmasq",
    "add-apt-repository -y ppa:deadsnakes/ppa",
    'APT_STATES="/var/lib/apt/extended_states"',
    "awk 1 /var/lib/apt/extended_states",
])
def test_the_guard_passes_apt_with_the_wait_and_text_for_people(text):
    assert not shell_misses(text), text


def test_the_guard_reads_the_code_literals():
    src = ('"""apt-get install foo — докстрока"""\n'
           'A = ["apt-get", "install", "-y", "foo"]\n'
           'B = ["apt-get", "install", "-o", "DPkg::Lock::Timeout=120", "foo"]\n'
           'C = ("apt-get", "update", "-q")\n'
           'D = "apt-get install -y foo"\n'
           'E = ["dpkg-query", "apt-get"]\n'
           'APT = "apt-get"\n'
           'F = [APT, "install", "-o", "DPkg::Lock::Timeout=120", "foo"]\n'
           'G = ["/usr/bin/apt-get", "install", "foo"]\n'
           'H = "/usr/bin/apt-get"\n'
           'I = "apt-get install -o DPkg::Lock::Timeout=120 foo"\n'
           'J = "apt"\n')
    assert sorted(int(m.split(":")[0]) for m in py_misses(src)) == [2, 4, 5, 6, 7, 9, 10], py_misses(src)
