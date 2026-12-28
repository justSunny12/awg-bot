"""В дереве нет отсылок к рабочим документам, которые живут вне
репозитория, — ни слова «концепт», ни номеров их параграфов и решений, ни меток
находок ревью и планов. Репозиторий публичный: читатель кода и документации
таких документов не видит, и отсылка к ним — пустая ссылка, а довод «почему
так» пропадает вместе с ней. Довод пишется словами на месте.

Что ловится:
- слово «концепт» в любой форме;
- параграф с номером через точку («§3.4.2») — у справочника `docs/README-bot.md`
  параграфы вида «§6g», у `docs/RELEASING.md` и `docs/ROADMAP.md` целые, и они
  законны; законны и параграфы RFC («RFC 5321 §4.1.1.1»); параграф словом
  («§ роль …»);
- «решение N» без даты (решение с датой — «решение 16.10.2026» — не отсылка);
- метки находок ревью и планов: `FIXES-…`, `Q1-05`, `F4-6`, `TQ-1`, серии
  вида `flow-3`, `quar-4`, `restore-12`, «вне оси», «план quo-3», заголовки
  групп тестов вида «── A12: …»;
- имя рабочего документа — файл `<имя>.md`, которого в репозитории нет
  («`slots.md`», «`gw/host.md`»): файлы `.md` дерева (`docs/README-bot.md`,
  `README.md`) законны;
- раздел рабочего документа римской цифрой с номером через точку («I.4»,
  «II.5.2»).

Метки текстов интерфейса (`Т-К5`, `Т-РУ11` …), «С9» и метки экранов (A03) —
идентификаторы, а не отсылки: сторож их не трогает. В `.py` смотрятся только
комментарии и докстринги — строки (сообщения проверок, подписи снимков) живут
по своим правилам; в остальных файлах — весь текст.

Исключения — закрытым перечнем с причиной; исключение, которому больше нечего
прикрывать, — красное.
"""
from __future__ import annotations

import functools
import io
import pathlib
import re
import tokenize

import pytest

from tests5.kit.arch import ROOT

pytestmark = pytest.mark.unit

REPO = ROOT
SELF = pathlib.Path(__file__).resolve()
ROOTS = ("awgbot", "install", "tools", "tests5", "docs", "awg-bot.sh", "build_release.sh")

# путь (файл или каталог с «/» на конце) → почему там можно
EXCLUDED = {
    "docs/CHANGELOG.md": "журнал выпусков — история, записи выпущенных версий не правятся",
    "tests5/fixtures/db420/": "снимки установки 4.2.0 — копия выпущенных файлов как есть",
    "tests5/guards/test_text_workdoc_refs.py": "сам сторож называет то, что ищет",
}

_SERIES = (r"flow|ui|restore|quar|join|logic|rlogic|rfp|quorum|net|cross|sec|upd|live|honest|rt|keys"
           r"|pair|guard|i1|quo|axis")
RULES = {
    "концепт": re.compile(r"концепт", re.I),
    "параграф через точку": re.compile(r"§\s*\d+\.\d"),
    "параграф словом": re.compile(r"§\s+[^\W\d_]"),
    "решение без даты": re.compile(r"решени[еяюй]\s+\d+(?![\d.–-])", re.I),
    "метка ревью": re.compile(
        r"FIXES-|(?<![\w-])(?:Q\d-\d|F\d-[\d*]|TQ-\d)"
        rf"|(?<![\w./-])(?:{_SERIES})-\d+(?![\w-])"
        r"|вне оси|(?:план|стенд) quo-|^\s*#\s*──\s*A\d{1,2}[:,]"),
    "рабочий документ по имени": re.compile(r"(?<![\w-])([\w-]+\.md)\b"),
    "раздел римской цифрой": re.compile(r"(?<![\w.])(?:I{1,3}|IV|VI{0,3})\.\d"),
}
_RFC = re.compile(r"RFC\s*\d+")
FILES_MIN = 2000                                # файлов в обходе; меньше — сторож смотрит не туда


@functools.lru_cache(maxsize=1)
def _tree_docs() -> frozenset[str]:
    """Имена файлов `.md` дерева: отсылка к ним — не к рабочему документу."""
    return frozenset([*(f.name for f in _files() if f.suffix == ".md"), *(f.name for f in REPO.glob("*.md"))])


def _excluded(rel: str) -> str | None:
    for key in EXCLUDED:
        if rel == key or (key.endswith("/") and rel.startswith(key)):
            return key
    return None


def _files():
    for name in ROOTS:
        p = REPO / name
        found = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
        for f in found:
            if "__pycache__" in f.parts:
                continue
            yield f


def _docstrings(toks):
    """Номера токенов-строк, стоящих отдельным выражением (докстринги и
    строки-комментарии)."""
    ids, prev = set(), None
    for i, t in enumerate(toks):
        if t.type == tokenize.STRING and (prev is None or prev.type in (
                tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.NL, tokenize.ENCODING)):
            j = i + 1
            while j < len(toks) and toks[j].type in (tokenize.STRING, tokenize.NL, tokenize.COMMENT):
                j += 1
            if j < len(toks) and toks[j].type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                ids.add(i)
        if t.type not in (tokenize.COMMENT, tokenize.NL):
            prev = t
    return ids


def _chunks(path: pathlib.Path, text: str):
    """(номер первой строки, текст) того, что сторож читает в файле."""
    if path.suffix != ".py":
        yield 1, text
        return
    toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    docs = _docstrings(toks)
    for i, t in enumerate(toks):
        if t.type == tokenize.COMMENT or (t.type == tokenize.STRING and i in docs):
            yield t.start[0], t.string


def scan_text(path: pathlib.Path, text: str):
    """(строка, правило, кусок) — все отсылки в тексте файла."""
    out = []
    for first, chunk in _chunks(path, text):
        for no, line in enumerate(chunk.splitlines(), first):
            for name, rx in RULES.items():
                for m in rx.finditer(line):
                    if name == "параграф через точку" and _RFC.search(line, 0, m.start()):
                        continue
                    if name == "рабочий документ по имени" and m.group(1) in _tree_docs():
                        continue
                    out.append((no, name, line.strip()[:120]))
    return out


@functools.cache
def _hits() -> tuple[tuple[str, int, str, str], ...]:
    """Все отсылки дерева — один обход на процесс прогона: его спрашивают две проверки. Пустой обход — провал здесь,
    а не «отсылок нет»."""
    out: list[tuple[str, int, str, str]] = []
    files = list(_files())
    assert len(files) >= FILES_MIN, f"обход видит {len(files)} файлов — сторож смотрит не туда"
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = f.relative_to(REPO).as_posix()
        out += [(rel, no, name, frag) for no, name, frag in scan_text(f, text)]
    return tuple(out)


def test_the_walk_sees_the_tree():
    """Сторож не зелёный по пустоте: каждый корень обхода на месте, файлов — тысячи."""
    assert all((REPO / name).exists() for name in ROOTS), [n for n in ROOTS if not (REPO / n).exists()]
    assert sum(1 for _ in _files()) >= FILES_MIN, "обход видит подозрительно мало файлов"


def test_the_tree_has_no_references_to_working_documents():
    bad =[f"{rel}:{no} [{name}] {frag}" for rel, no, name, frag in _hits() if not _excluded(rel)]
    assert not bad, "отсылки к рабочим документам (довод — словами на месте):\n" + "\n".join(bad)


def test_every_exclusion_still_covers_something():
    """Исключение без попаданий — мёртвый пропуск: под него молча подпадёт
    новое. Поправили файл — убери строку из EXCLUDED."""
    used = {_excluded(rel) for rel, *_ in _hits()}
    stale = sorted(set(EXCLUDED) - used)
    assert not stale, f"исключения, которым нечего прикрывать: {stale}"


@pytest.mark.parametrize("line, hit", [
    ("# (концепт «кворум» §3.5)", True),
    ("# по Концепту", True),
    ("# правило лидера (§3.4.2): живая вторая сторона", True),
    ("# справочник docs/README-bot.md §6g", False),
    ("# docs/RELEASING.md §5", False),
    ("# (RFC 5321 §4.1.1.1: в EHLO — полное имя)", False),
    ("# (§ роль peer_admin)", True),
    ("# (§12, решение 1)", True),
    ("# решение 16.10.2026", False),
    ("# решение 25–26.10.2026", False),
    ("# ── правки по ревью (FIXES-uupd-2) ──", True),
    ("# ── ввод кода (Q1-05) ──", True),
    ("# ── F4-6: эпоха ──", True),
    ("# ── A12: мой хвост в сводке ──", True),
    ("# (TQ-2, сторона кандидата)", True),
    ("# повтор после обрыва (join-1)", True),
    ("# возврат не удался (quar-4)", True),
    ("# ── вне оси ──", True),
    ("# стенд quo-4, сценарий з", True),
    ("# Т-К5 — кнопки, Т-РУ11 один раз", False),
    ("# правки гостя путём С9", False),
    ("# экраны A03 и A04", False),
    ("# режим --join-stage, файл .join-prev, restore-pending.tgz.enc", False),
    ("# снимок base-7, слот gw-0, поколение gen-2", False),
    ("# (`slots.md` II.3 `cfg`)", True),
    ("# фрагмент стороны хоста `gw/host.md`", True),
    ("# справочник README-bot.md и README.md", False),
    ("# раздел II.12 — голая карточка", True),
    ("# правила I.4", True),
    ("# выпуск 4.2.0, адрес 10.8.1.1, строка I1 интерфейса", False),
])
def test_the_rules_tell_references_from_identifiers(tmp_path, line, hit):
    """Сторож самого сторожа: отсылки ловятся, законные ссылки и
    идентификаторы — нет; иначе зелёный прогон ничего не значит."""
    assert bool(scan_text(tmp_path / "probe.sh", line + "\n")) is hit


def test_in_python_only_comments_and_docstrings_are_read(tmp_path):
    src = ('"""Модуль (концепт §3.1)."""\n'
           'def f():\n    """Функция (quar-4)."""\n'
           '    return "строка (flow-12)"  # комментарий (Q1-05)\n'
           'assert True, "сообщение — решение 7"\n')
    found = {(no, name) for no, name, _ in scan_text(tmp_path / "probe.py", src)}
    assert found == {(1, "концепт"), (1, "параграф через точку"), (3, "метка ревью"), (4, "метка ревью")}
