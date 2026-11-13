"""Событие выпускается одним путём: либо в очередь событий (`emit`), либо прежним уведомлением
(`Notification(…, kind=…)`), не обоими.

Пока области переводятся на очередь, оба пути живут рядом, и оба доставляют: имя, которое в
одном месте уже выпускается в очередь, а в другом ещё уведомлением, придёт человеку дважды
(или в разном виде — со звуком и без, одному аккаунту и всем). Имя переводится целиком: все
его места выпуска разом.

Действия «после доставки»: имя действия в таблице сборки — из каталога; имя каталога, которого
нет ни в таблицах, ни в перечне ещё не переведённых, — отметка «сказано» не поставится никогда,
и событие будет приходить снова и снова.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from awgbot.agent import acks
from awgbot.proto import events_load

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2] / "awgbot"

# Действия «после доставки» событий, чьи места выпуска ещё не переведены на очередь: «сказано»
# им пока ставит прежний путь (on_sent). Перечень только сокращается; пуст — путь снят.
AFTER_ACK_PENDING = {
    "firewall.trial_told",
    "gw.reserve_note_sent", "gw.streak_armed", "gw.streak_disarmed", "gw.token_note_shown",
    "health.resource_armed", "health.resource_disarmed",
    "reserve.own_moved_done",
    "resolver.admin_alert_armed", "resolver.admin_alert_disarmed",
    "updates.result_shown", "updates.rolled_told",
}


def _event_name(node: ast.AST) -> str:
    """`ev.evt_x` или `events.evt_x` → `evt_x`; иначе пусто."""
    if isinstance(node, ast.Attribute) and node.attr.startswith("evt_"):
        return node.attr
    return ""


def _paths() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    emitted: dict[str, set[str]] = {}
    noted: dict[str, set[str]] = {}
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = str(path.relative_to(ROOT.parent))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            called = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            if called == "emit":
                # выпуск напрямую и через нить: `emit(ev.x, …)`, `to_thread(….emit, ev.x, …)`
                for arg in node.args[:1]:
                    if _event_name(arg):
                        emitted.setdefault(_event_name(arg), set()).add(f"{rel}:{node.lineno}")
            elif called == "to_thread" and len(node.args) > 1 and isinstance(node.args[0], ast.Attribute) \
                    and node.args[0].attr == "emit" and _event_name(node.args[1]):
                emitted.setdefault(_event_name(node.args[1]), set()).add(f"{rel}:{node.lineno}")
            for kw in node.keywords:
                if kw.arg == "kind" and _event_name(kw.value):
                    noted.setdefault(_event_name(kw.value), set()).add(f"{rel}:{node.lineno}")
    return emitted, noted


def test_an_event_is_issued_by_one_path_only():
    emitted, noted = _paths()
    assert emitted, "ни одного выпуска в очередь не найдено — разбор слеп"
    both = {name: (sorted(emitted[name]), sorted(noted[name])) for name in sorted(set(emitted) & set(noted))}
    assert not both, f"событие выпускается и в очередь, и прежним уведомлением: {both}"


def test_the_probe_sees_a_notification_with_a_name():
    _emitted, noted = _paths()
    assert len(noted) > 20, "прежних уведомлений с именем события почти не найдено — разбор слеп"


def test_every_after_ack_of_the_catalog_is_wired_or_still_on_the_former_path():
    named = {name for r in events_load.catalog().values() for v in (r.variants or ("",))
             for name in (r.resolved(v).after_ack, r.resolved(v).after_fail)}
    named.discard("")
    src = (ROOT / "agent" / "acks.py").read_text(encoding="utf-8")
    wired = {n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Constant) and isinstance(n.value, str)
             and n.value in named}
    assert wired, "в таблицах действий нет ни одного имени каталога — разбор слеп"
    assert wired | AFTER_ACK_PENDING == named, (
        f"нет нигде: {sorted(named - wired - AFTER_ACK_PENDING)}; лишние: {sorted((wired | AFTER_ACK_PENDING) - named)}")
    assert not wired & AFTER_ACK_PENDING, f"и в таблице, и в перечне не переведённых: {sorted(wired & AFTER_ACK_PENDING)}"
    assert hasattr(acks, "server") and hasattr(acks, "gateway")
