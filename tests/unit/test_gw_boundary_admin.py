"""Администратора шлюза называют только два пути: сопряжение (момент доверия — команду
на шлюзе запустил root, код ввёл администратор сервера) и ответ человека на вопрос о
разделе администратора. Применение документа с сервера привязок не трогает никогда.

Цена ошибки: раздел администратора, применённый молча, — взломанный сервер называет
свой аккаунт администратором шлюза, разделом бота ставит своего бота и получает панель
шлюза и его SSH-доступ.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
GW = ROOT / "awgbot" / "agent" / "gw"
PUT = "admin_put"
# где шлюз вправе назвать администратора: файл → функции
ALLOWED = {"awgbot/agent/gw/join/_body.py": {"ok_in"}, "awgbot/agent/gw/cfg/_id1.py": {"accept"}}
# кто вправе позвать принятие раздела: файл → функции
ACCEPT_CALLERS = {"awgbot/agent/gw/cfg/_decide.py": {"answer"}}


def _calls(root: Path, attr: str) -> list[tuple[str, str, int]]:
    """(файл, функция, строка) каждого вызова `<…>.attr(…)` или `attr(…)` под `root`."""
    out = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name != attr:
                continue
            inside = [f for f in funcs if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)]
            func = max(inside, key=lambda f: f.lineno).name if inside else "<module>"
            out.append((str(path.relative_to(ROOT)), func, node.lineno))
    return out


def test_the_gateway_names_its_admin_only_at_pairing_and_at_the_answer():
    calls = _calls(GW, PUT)
    assert calls, "поиск вызовов промахнулся — сторож был бы зелёным даром"
    stray = [(f, fn, line) for f, fn, line in calls if fn not in ALLOWED.get(f, ())]
    assert stray == [], f"администратор шлюза назван мимо сопряжения и ответа на вопрос: {stray}"
    assert {f for f, _fn, _l in calls} == set(ALLOWED), "одно из двух мест пропало — проверь перечень"


def test_the_admin_section_is_accepted_only_by_the_answer_of_a_person():
    calls = [c for c in _calls(GW / "cfg", "accept") if c[0] != "awgbot/agent/gw/cfg/_id1.py"]
    assert calls, "поиск вызовов промахнулся — сторож был бы зелёным даром"
    stray = [(f, fn, line) for f, fn, line in calls if fn not in ACCEPT_CALLERS.get(f, ())]
    assert stray == [], f"раздел администратора принимается мимо ответа человека: {stray}"


def test_the_document_application_never_touches_the_admin_bindings():
    apply = (GW / "cfg" / "_apply.py").read_text(encoding="utf-8")
    tree = ast.parse(apply)
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | \
            {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert PUT not in names and "accept" not in names, "применение документа зовёт принятие раздела администратора"


def test_the_scanner_sees_a_planted_call(tmp_path):
    (tmp_path / "x.py").write_text("def apply(c):\n    c.identity.admin_put([])\n", encoding="utf-8")
    global ROOT
    old, ROOT = ROOT, tmp_path
    try:
        assert _calls(tmp_path, PUT) == [("x.py", "apply", 2)]
    finally:
        ROOT = old
