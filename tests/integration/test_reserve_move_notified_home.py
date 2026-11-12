"""Отметка «переподключи VPN уже ушло» (`move_notified`) снимается на каждом пути домой, где эпизод
кончился: итог возврата, резерв вернулся пустым после «вернуть без резерва», вебхук резерва снят без
рычага, оба «остатка» отъезда (сорванное «забираю» кворума, остаток вебхука), срыв переезда.

Отметку ставит гость, основа применяет её в следовании (ключ-решение журнала, едет в реплике). Путь
домой, который её не снял, отдаёт её в пакет следующему гостю — и тот, увидев отметку, пользователям
«переподключи VPN» не шлёт. Без права записи (лидер огражён без кворума) сброс откладывается
(`move_notified_due`) и делается тактом дома — тем же правилом, что у итога возврата.

Сторож разбором дерева: каждый переход домой в коде зовёт сброс после перехода — или стоит в
закрытом перечне с причиной (дом, где эпизод ещё не кончился).

Цена ошибки: при следующем переезде пользователи не узнают, что VPN надо переподключить, а клиенты
AmneziaVPN за сменой адреса за именем не следуют — пользователи без VPN и не знают почему.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from awgbot.agent.reserve.move import outbound_episode as episode
from awgbot.util import timeutil

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_force_home import _forced_home, gone

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["gone"]

KEY = "move_notified"
TS = "2026-11-01T10:00:00+03:00"


def _mark(svc) -> None:
    """Отметка в базе основы — как её кладёт событие гостя, применённое следованием."""
    with svc.db.jrn_aside():
        svc.db.set_state(KEY, TS)


def _left(svc) -> str:
    return str(svc.db.get_state(KEY) or "")


def _no_merge(w) -> None:
    _forced_home(w)                                       # рычаг: домой с ожиданием реплики
    rm.st_in(w.svc, **{"in": "idle"})                     # резерв вернулся пустым
    w.svc._lv.state = "ok"
    w.svc.reserve_out_tick()


def _stuck(w) -> None:
    rm.go_away(w.svc, kind="dead")
    w.svc.reserve_stuck_home()                            # deleteWebhook прошёл: домой без возврата


def _remainder(by: str, check: str):
    def run(w) -> None:
        rm.go_away(w.svc, kind="dead")
        w.svc.rsv_update("rsv_out", by=by, home_since=timeutil.now_iso())
        setattr(w.svc, check, lambda *a: True)
        w.svc._tick_away(w.svc.rsv_get("rsv_out"))
    return run


def _fail(step: str, released: bool):
    def run(w) -> None:
        rm.to_step(w.svc, step)
        w.svc._move_fail("DUMMY-reason", released=released)
    return run


def _return_done(w) -> None:
    rm.go_away(w.svc)
    w.svc.reserve_set_out("returning", kind="button", step="relay")
    w.svc._return_done([])


HOMES = {"return_done": _return_done, "no_merge": _no_merge, "stuck": _stuck,
         "share_remainder": _remainder("share", "_share_remainder"),
         "webhook_remainder": _remainder("webhook", "_webhook_remainder"),
         "fail_pkg": _fail("pkg", False), "fail_release": _fail("release", True)}


@pytest.mark.parametrize("how", list(HOMES))
def test_every_way_home_drops_the_reconnect_mark_of_the_episode(gone, how):
    svc = gone.svc
    _mark(svc)
    HOMES[how](gone)
    out = svc.rsv_get("rsv_out")
    assert svc.reserve_out() == "home" and not out.get("await_merge"), f"{how}: подготовка — не дома: {out}"
    if out.get("move_notified_due"):
        svc._tick_home(out)                               # отложенный сброс — тактом дома, как у итога возврата
    assert _left(svc) == "", f"{how}: отметка «переподключи VPN» прошлого эпизода осталась: {_left(svc)!r}"
    assert not svc.rsv_get("rsv_out").get("move_notified_due")


def test_the_lever_home_still_waiting_for_the_replica_keeps_the_mark(gone):
    """Рычаг: дом с ожиданием слияния — возврат ещё идёт, эпизод не кончился: отметка на месте."""
    svc = gone.svc
    _mark(svc)
    _forced_home(gone)
    assert svc.reserve_out() == "home" and svc.rsv_get("rsv_out").get("await_merge") is True
    assert _left(svc) == TS


def test_a_failed_move_without_the_write_right_drops_the_mark_once_the_right_is_back(mv):
    """Срыв переезда, а право записи не здесь (огорожен без кворума): отметка ждёт права записи и
    снимается тактом дома — итог срыва не теряется на отказе базы."""
    svc = mv.svc
    _mark(svc)
    assert svc.db.jrn_fence(why="кворум: да 0 из 2") is not None
    rm.to_step(svc, "release")
    svc._move_fail("DUMMY-reason", released=True)
    assert svc.reserve_out() == "home"
    out = svc.rsv_get("rsv_out")
    assert _left(svc) == TS and out.get("move_notified_due") is True, out
    svc._tick_home(out)
    assert _left(svc) == TS, "сброс без права записи"
    assert svc.db.jrn_unfence(why="кворум: да 2 из 2") is not None
    svc._tick_home(svc.rsv_get("rsv_out"))
    assert _left(svc) == "" and not svc.rsv_get("rsv_out").get("move_notified_due")


# ── сторож: переход домой зовёт сброс ────────────────────────────────────────

RESET = "reserve_move_notified_reset"

# Дом, где эпизод ещё не кончился или ключей пары нет, — и почему.
NOT_AN_END: dict[str, str] = {
    "awgbot/agent/reserve/move/outbound_return.py::_tick_returning":
        "резерв снова пропал до реплики после рычага: дом с ожиданием слияния, возврат идёт",
    "awgbot/agent/reserve/pair/pairing.py::_pair_linked":
        "новая пара: эпизода не было, снятие прежней пары уже очистило ключи пары (отметка среди них)",
}


def _is_home(node: ast.Call) -> bool:
    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
    if name == "reserve_set_out" and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "home":
        return True
    return any(kw.arg in ("state", "to") and isinstance(kw.value, ast.Constant) and kw.value.value == "home"
               for kw in node.keywords)


def _resets_after(scope: ast.AST, line: int) -> bool:
    for n in ast.walk(scope):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == RESET and n.lineno > line:
            return True
    return False


def unreset_homes(tree: ast.AST, where: str) -> dict[str, int]:
    """Переходы домой без сброса после них: «файл::функция» → строка. Сброс ищется в ближайшей ветке
    `if`, внутри которой стоит переход (два «остатка» — две ветки одной функции), иначе — в функции."""
    parents: dict[ast.AST, ast.AST] = {}
    for p in ast.walk(tree):
        for c in ast.iter_child_nodes(p):
            parents[c] = p
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_home(node)):
            continue
        fn, scope, cur = None, None, node
        while cur in parents:
            par = parents[cur]
            if scope is None and isinstance(par, ast.If) and any(cur is s or cur in ast.walk(s) for s in par.body):
                scope = ast.Module(body=list(par.body), type_ignores=[])
            if isinstance(par, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = par
                break
            cur = par
        if fn is None:
            continue
        if not _resets_after(scope if scope is not None else fn, node.lineno):
            found.setdefault(f"{where}::{fn.name}", node.lineno)
    return found


def test_every_transition_home_in_the_code_drops_the_mark_or_says_why_not():
    root = Path(episode.__file__).resolve().parents[4]
    found: dict[str, int] = {}
    for path in sorted((root / "awgbot").rglob("*.py")):
        where = str(path.relative_to(root))
        found.update(unreset_homes(ast.parse(path.read_text(encoding="utf-8")), where))
    loose = {k: v for k, v in found.items() if k not in NOT_AN_END}
    assert loose == {}, f"путь домой без сброса «переподключи VPN»: {loose}"
    stale = sorted(set(NOT_AN_END) - set(found))
    assert stale == [], f"в перечне исключений — место, которое больше не нарушает: {stale}"
    assert all(why.strip() for why in NOT_AN_END.values())


def test_the_guard_catches_a_way_home_without_the_reset():
    src = (
        "def a(self):\n"
        "    self.reserve_set_out('home', step='')\n"
        "def b(self):\n"
        "    self.reserve_set_out('home')\n"
        "    self.reserve_move_notified_reset()\n"
        "def c(self, cur):\n"
        "    if x:\n"
        "        cur.update(state='home')\n"
        "        self.reserve_move_notified_reset()\n"
        "    if y:\n"
        "        cur.update(state='home')\n"
        "def d(self):\n"
        "    self.reserve_move_notified_reset()\n"
        "    self._out_cas('away', to='home')\n"
    )
    assert unreset_homes(ast.parse(src), "x.py") == {"x.py::a": 2, "x.py::c": 11, "x.py::d": 14}
