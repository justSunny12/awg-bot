"""Шов «скрипт ↔ инструмент подключения»: каждая форма `cli_tool join …` в awg-bot.sh принимается `tools/join.py`
(не код 2 — «не по форме»), и обратно — у инструмента нет формы, которой скрипт не зовёт. Цепочка `__join`:
установщик и вторая половина обновления зовут только формы, которые глагол принимает.

Цена ошибки: форма, которой инструмент не знает, — первый прогон шлюза кончается справкой вместо кода сверки;
форма инструмента, которой никто не зовёт, — мёртвый интерфейс, о котором бот не знает.
"""
from __future__ import annotations

import re

import pytest

from tests5.kit.shell import LIB_DIR, ROOT, SCRIPT
from tools import agentcli
from tools import join as join_cli

pytestmark = pytest.mark.unit

TEXT = SCRIPT.read_text(encoding="utf-8")
INSTALLER = (ROOT / "install" / "awg-bot-install.sh").read_text(encoding="utf-8")
UPDATE = "\n".join((LIB_DIR / f).read_text(encoding="utf-8")       # обновление целиком: пять частей
                   for f in ("update.sh", "updver.sh", "updpost.sh", "updguard.sh", "updhold.sh"))


def _code(text: str) -> str:
    """Текст без строк-комментариев: формы в комментариях — не вызовы."""
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _script_forms() -> set[tuple[str, ...]]:
    found = re.findall(r"\bcli_tool join((?: [^\s;|&)]+)*)", _code(TEXT))
    assert found, "awg-bot.sh не зовёт инструмент подключения — тест устарел"
    return {tuple(f.split()) for f in found}


def _tool_forms() -> set[tuple[str, ...]]:
    """Формы из справки инструмента: то, что он объявляет."""
    out = set()
    for alt in join_cli.USAGE.removeprefix("usage:").split(" | "):
        assert "tools.join" in alt, alt
        out.add(tuple(alt.split("tools.join", 1)[1].split()))
    return out


def test_the_script_and_the_tool_know_the_same_forms():
    assert _script_forms() == _tool_forms()


@pytest.mark.parametrize("form", sorted(_script_forms()))
def test_every_form_of_the_script_is_taken_by_the_tool(monkeypatch, form):
    def absent(*_a, **_k):
        raise agentcli.Absent("/run/awg-agent/agent.sock", True)

    monkeypatch.setattr(join_cli.agentcli, "connect", absent)
    rc = join_cli.main(list(form), env={join_cli.ENV: "AWGJ1.DUMMY"}, sleep=lambda _s: None)
    assert rc == agentcli.RC_ABSENT, f"форма {form}: код {rc}"


def test_a_form_nobody_calls_is_out_of_form_for_the_tool(monkeypatch):
    """Проверка выше различает: чужая форма — код 2, агента не спрашивают."""
    monkeypatch.setattr(join_cli.agentcli, "connect", lambda *_a, **_k: pytest.fail("агент позван"))
    assert join_cli.main(["--status"], env={join_cli.ENV: "AWGJ1.DUMMY"}) == agentcli.RC_USAGE


def test_the_callers_of_the_verb_use_only_its_forms():
    calls = re.findall(r'awg-bot\.sh" __join((?: [^\s;|&)<>]+)*)', _code(INSTALLER))
    calls += re.findall(r'exec "\$SELF_PATH" __join((?: [^\s;|&)<>]+)*)', _code(UPDATE))
    assert calls, "вызовов __join нет — тест устарел"
    assert {tuple(c.split()) for c in calls} == {(), ("--going",)}, calls
