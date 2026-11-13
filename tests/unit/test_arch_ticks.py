"""Такты: ядро агента называет свои такты само, а задания планировщика ролей не рассылают.

Два правила, оба — по тексту `awgbot/runtime/scheduler/**`:
- такты ядра (уборки журнала действий, исходов действий и очереди событий, письмо по срочному
  событию без подтверждения) ставит один помощник `add_kernel_jobs` — по разу в каждом планировщике
  роли; своих заданий с той же работой у планировщиков нет;
- задание зовёт модуль, а не рассылает: события выпускает сам модуль в очередь. Мест, где задание
  ещё передаёт что-то уведомителю (`send_notifications`, параметры `send`/`resend`), может
  становиться только меньше — потолок ниже снижается вместе с ними, до нуля;
- задание зовёт такт модуля, а не собирает его само: обращений планировщика к прежнему слою
  (`services.<имя>`), к базе (`db.<метод>(`), к настройкам (`settings.get*`) и вопросов «в
  следовании ли хост» (`following`) может становиться только меньше — что и когда делать,
  решает модуль в своём такте, а планировщик только будит.

Цена ошибки: вторая уборка той же таблицы другим заданием — два писателя на одну работу и разные
сроки; планировщик роли без тактов ядра — очередь событий не будит никто, письма по срочному нет,
таблицы растут; задание, которое снова рассылает само, — сообщение мимо очереди: без срока ожидания,
без письма по неподтверждённому, без записи «доставлено»; правило, оставшееся в задании
планировщика («в следовании не делаем», порог из настройки), не видно ни модулю, ни его тестам —
и на втором сервере пары такт делает то, что модуль считает запрещённым.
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
# обращений планировщика мимо такта модуля, по виду: только вниз
REACH_CEILINGS = {"services": 95, "db": 1, "settings": 25, "following": 7}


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


def reaches(trees: dict[str, ast.Module]) -> dict[str, list[str]]:
    """Обращения заданий мимо такта модуля, по виду: `services.<имя>` (и `svc.<имя>`),
    вызов метода у приёмника `db`, вызов `settings.get*`, имя `following` (вызовом или
    переданное на исполнение)."""
    out: dict[str, list[str]] = {kind: [] for kind in REACH_CEILINGS}
    for name, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                if isinstance(node.value, ast.Name) and node.value.id in ("services", "svc"):
                    out["services"].append(f"{name}:{node.lineno} {node.value.id}.{node.attr}")
                if node.attr == "following":
                    out["following"].append(f"{name}:{node.lineno} {ast.unparse(node)}")
            elif isinstance(node, ast.Name) and node.id == "following":
                out["following"].append(f"{name}:{node.lineno} following")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                recv = node.func.value
                last = recv.id if isinstance(recv, ast.Name) else recv.attr if isinstance(recv, ast.Attribute) else ""
                if last == "db":
                    out["db"].append(f"{name}:{node.lineno} {ast.unparse(node.func)}")
                elif last == "settings" and node.func.attr.startswith("get"):
                    out["settings"].append(f"{name}:{node.lineno} {ast.unparse(node.func)}")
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


@pytest.mark.parametrize("kind", sorted(REACH_CEILINGS))
def test_the_reach_of_scheduler_jobs_past_module_ticks_only_goes_down(kind):
    found = reaches(_trees())[kind]
    ceiling = REACH_CEILINGS[kind]
    assert len(found) <= ceiling, (f"задание планировщика снова само ходит мимо такта модуля ({kind}) — "
                                   f"стало {len(found)} при потолке {ceiling}:\n  " + "\n  ".join(found))
    assert len(found) == ceiling, f"мест «{kind}» стало меньше — опусти потолок до {len(found)}"


def test_the_reach_guard_sees_planted_places():
    planted = {"x.py": ast.parse("from awgbot.common import settings\n"
                                 "async def job(services, db):\n"
                                 "    if await asyncio.to_thread(pkg.following, services):\n        return\n"
                                 "    if following(services) or settings.get_bool('x'):\n        return\n"
                                 "    rows = services.db.list_all_devices()\n"
                                 "    db.set_state('k', settings.get('y'))\n"
                                 "    await services.agent.traffic.tick()\n"),
               "clean.py": ast.parse("async def job(agent):\n    await agent.traffic.tick()\n"
                                     "    return settings.set_value('x', 1), database.get('k')\n")}
    got = reaches(planted)
    assert got["services"] == ["x.py:7 services.db", "x.py:9 services.agent"]
    assert sorted(got["following"]) == ["x.py:3 pkg.following", "x.py:5 following"]
    assert sorted(got["db"]) == ["x.py:7 services.db.list_all_devices", "x.py:8 db.set_state"]
    assert sorted(got["settings"]) == ["x.py:5 settings.get_bool", "x.py:8 settings.get"]


def test_the_guards_see_planted_places():
    planted = {"x.py": ast.parse("async def job():\n    await pkg.send_notifications(bot, notes)\n"
                                 "    await tick(services, send=send)\n"
                                 "    services.agent.events.escalate()\n"
                                 "scheduler.add_job(job, id='events_escalate')\n"
                                 "add_kernel_jobs(scheduler, services)\n")}
    assert sends(planted) == ["x.py:2 send_notifications", "x.py:3 send="]
    assert own_purges(planted) == ["x.py:4 escalate", "x.py:5 задание events_escalate"]
    assert kernel_calls(planted) == {"x.py": 1}
