"""Границы провода (`agent/wire/**`): закрытый перечень файлов, импорты только разрешённых договоров, ни часов,
ни сети, ни базы, ни настроек, русских строк нет (кроме штампа контракта линка).

Цена ошибки: провод, импортирующий модуль агента, — то, что оба конца обязаны понимать одинаково, начинает
зависеть от решений одной стороны; часы или сокет в проводе — форма слова зависит от хоста; русская строка в
проводе — слова для человека уезжают на другую сторону вместо кодов.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WIRE = ROOT / "awgbot" / "agent" / "wire"

FILES = {
    "envelope.py", "token.py", "ident.py", "keys.py", "sas.py",
    "_shape.py",                     # общий строгий перевод «тело слова ↔ датакласс» словарей пары и кворума
    "gwchan/link.py", "gwchan/wgconf.py", "gwchan/sign.py", "gwchan/jointoken.py", "gwchan/relay.py",
    "gwchan/kinds.py", "gwchan/forms.py", "gwchan/reasons.py", "gwchan/doc.py", "gwchan/check.py",
    "gwchan/check_conf.py", "gwchan/prints.py", "gwchan/snapshot.py", "gwchan/keep.py", "gwchan/ownlists.py",
    "gwchan/services.py",
    "pair/__init__.py", "pair/words.py", "pair/st.py", "pair/jrn.py", "pair/guest.py", "pair/invite.py",
    "pair/pairing.py", "pair/pkg.py",
    "quorum/__init__.py", "quorum/words.py", "quorum/probe.py", "quorum/nodes.py", "quorum/members.py",
    "quorum/timing.py", "quorum/addrs.py",
    "live/__init__.py", "live/liveness.py", "live/evidence.py",
}
CYR = re.compile(r"[А-Яа-яЁё]")
FORBIDDEN_STD = {"time", "socket", "sqlite3", "subprocess", "asyncio", "urllib", "http", "selectors"}


def _files():
    return sorted(p.relative_to(WIRE).as_posix() for p in WIRE.rglob("*.py") if "__pycache__" not in p.parts)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.append(node.module)
    return out


def _strings(path: Path) -> list[tuple[int, str]]:
    """Строковые литералы, кроме докстрок модуля, классов и функций."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_closed_list_of_files():
    assert set(_files()) == FILES, f"лишние: {set(_files()) - FILES}; нет: {FILES - set(_files())}"


@pytest.mark.parametrize("rel", sorted(f for f in FILES if f.split("/")[0] in ("pair", "quorum", "live")))
def test_reserve_wire_imports_only_proto_types_wire_and_stdlib(rel):
    for mod in _imports(WIRE / rel):
        top = mod.split(".")[0]
        if top == "awgbot":
            assert mod == "awgbot.proto.types" or mod.startswith("awgbot.agent.wire"), f"{rel}: импорт {mod}"
        else:
            assert top in sys.stdlib_module_names, f"{rel}: импорт не из стандартной библиотеки {mod}"
            assert top not in FORBIDDEN_STD, f"{rel}: {mod} — часы, сеть, база или процессы в проводе резерва"


@pytest.mark.parametrize("rel", sorted(FILES))
def test_wire_reads_no_clock(rel):
    """Часов в проводе нет ни в одном файле: время слова (`ts` конверта, `ts` токена `GW1`) — аргумент `now`."""
    src = (WIRE / rel).read_text(encoding="utf-8")
    assert "time" not in {m.split(".")[0] for m in _imports(WIRE / rel)}, f"{rel}: импорт time"
    assert not re.search(r"\b(datetime\.now|date\.today|time\.time|monotonic)\(", src), f"{rel}: чтение часов"


@pytest.mark.parametrize("rel", sorted(FILES))
def test_wire_does_not_import_agent_modules(rel):
    allowed = ("awgbot.proto.types", "awgbot.agent.wire", "awgbot.core.link.model", "awgbot.core.dns.model",
               "awgbot.proto.release")
    for mod in _imports(WIRE / rel):
        if mod.startswith("awgbot"):
            assert mod.startswith(allowed), f"{rel}: провод импортирует {mod}"


@pytest.mark.parametrize("rel", sorted(FILES))
def test_no_russian_literals_except_the_link_stamp(rel):
    for line, text in _strings(WIRE / rel):
        if CYR.search(text):
            assert rel == "gwchan/wgconf.py" and "контракт линка" in text, f"{rel}:{line}: русская строка {text!r}"


def test_every_gwchan_file_is_a_form_of_both_ends():
    """Каждый файл `wire/gwchan` — общая форма двух концов: перечня возможностей и прежней формы в нём нет."""
    for rel in FILES:
        if rel.startswith("gwchan/"):
            src = (WIRE / rel).read_text(encoding="utf-8")
            assert "_PRIOR" not in src and "prior/" not in src, f"{rel}: прежняя форма"
    assert not (WIRE / "gwchan" / "prior").exists() and not (WIRE / "pair" / "prior").exists()
