"""Такты: ядро агента называет свои такты само, а задания планировщика ролей не рассылают.

Два правила, оба — по тексту `awgbot/runtime/scheduler/**`:
- такты ядра (уборки журнала действий, исходов действий и очереди событий, письмо по срочному
  событию без подтверждения) ставит один помощник `add_kernel_jobs` — по разу в каждом планировщике
  роли; своих заданий с той же работой у планировщиков нет;
- задание зовёт модуль, а не рассылает: события выпускает сам модуль в очередь. Мест, где задание
  ещё передаёт что-то уведомителю (`send_notifications`, параметры `send`/`resend`), может
  становиться только меньше — потолок ниже снижается вместе с ними, до нуля.

Цена ошибки: вторая уборка той же таблицы другим заданием — два писателя на одну работу и разные
сроки; планировщик роли без тактов ядра — очередь событий не будит никто, письма по срочному нет,
таблицы растут; задание, которое снова рассылает само, — сообщение мимо очереди: без срока ожидания,
без письма по неподтверждённому, без записи «доставлено».
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from awgbot.runtime.scheduler import kernel as kjobs

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SCHED = ROOT / "awgbot" / "runtime" / "scheduler"

SENDS_CEILING = 16                      # вызовов уведомителя и передач `send`/`resend` в заданиях: только вниз


def _trees() -> dict[str, ast.Module]:
    return {p.name: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(SCHED.glob("*.py"))}


def _name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def kernel_calls(trees: dict[str, ast.Module]) -> dict[str, int]:
    """Сколько раз каждый модуль планировщика ставит такты ядра."""
    return {name: sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call) and _name(n) == "add_kernel_jobs")
            for name, tree in trees.items()}


def sends(trees: dict[str, ast.Module]) -> list[str]:
    """Места, где задание передаёт что-то уведомителю: вызов `send_notifications` и
    именованные аргументы `send`/`resend` у вызовов."""
    out: list[str] = []
    for name, tree in trees.items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if _name(node) == "send_notifications":
                out.append(f"{name}:{node.lineno} send_notifications")
            out += [f"{name}:{node.lineno} {kw.arg}=" for kw in node.keywords if kw.arg in ("send", "resend")]
    return out


def own_purges(trees: dict[str, ast.Module]) -> list[str]:
    """Задания планировщика, которые сами зовут уборки ядра или будят очередь событий."""
    out: list[str] = []
    for name, tree in trees.items():
        if name == "kernel.py":
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _name(node) in ("escalate", "ActionLog", "DbIdem"):
                out.append(f"{name}:{node.lineno} {_name(node)}")
            if isinstance(node, ast.Constant) and node.value in ("events_escalate", "gw_actions_purge"):
                out.append(f"{name}:{node.lineno} задание {node.value}")
    return out


def test_every_role_scheduler_sets_the_kernel_jobs_once():
    calls = kernel_calls(_trees())
    assert {n: c for n, c in calls.items() if c} == {"client.py": 1, "guest.py": 1, "gateway.py": 1}, calls


def test_no_scheduler_job_repeats_the_work_of_a_kernel_job():
    assert own_purges(_trees()) == []


def test_the_kernel_names_are_the_names_of_the_contract():
    assert all(name.startswith("kernel.") for name in kjobs.KERNEL_JOBS) and len(set(kjobs.KERNEL_JOBS)) == 4


def test_the_number_of_jobs_that_send_by_themselves_only_goes_down():
    found = sends(_trees())
    assert len(found) <= SENDS_CEILING, "задание снова рассылает само:\n  " + "\n  ".join(found)
    assert len(found) == SENDS_CEILING, f"мест стало меньше — опусти потолок до {len(found)}"


def test_the_guards_see_planted_places():
    planted = {"x.py": ast.parse("async def job():\n    await pkg.send_notifications(bot, notes)\n"
                                 "    await tick(services, send=send)\n"
                                 "    services.agent.events.escalate()\n"
                                 "scheduler.add_job(job, id='events_escalate')\n"
                                 "add_kernel_jobs(scheduler, services)\n")}
    assert sends(planted) == ["x.py:2 send_notifications", "x.py:3 send="]
    assert own_purges(planted) == ["x.py:4 escalate", "x.py:5 задание events_escalate"]
    assert kernel_calls(planted) == {"x.py": 1}
