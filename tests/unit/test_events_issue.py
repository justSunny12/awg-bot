"""Места выпуска событий: имя — константа каталога, вариант — из перечня имени,
адресаты — из записи, сторона события шлюза — по месту.

Сейчас событие называет уведомление прежнего вида (`Notification(kind=…,
variant=…)`): место выпуска называет его именованным аргументом `kind` со
ссылкой на константу, а не строкой; число неназванных мест только убывает. Модули
агента выпускают событие вызовом `emit(имя, вариант, поля, to=…)`: имя —
константа каталога (или константа модуля, равная имени из каталога), вариант —
литерал из перечня этого имени; вариант переменной — только в закрытом перечне
мест с причиной; роли в `to=` литералом — из адресатов записи в этом варианте.

Цена ошибки: имя строкой с опечаткой — событие, которого нет в каталоге, уходит
в журнал и тесты как настоящее; вариант не из перечня — тест проводки сверяет
то, чего код не выпускает; адресат вне записи — событие уходит тому, кому его
не решали говорить; событие шлюза с чужой стороной — его адресатов и сроки
решают не для того процесса, который его выпускает.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

import pytest

from awgbot.proto import events as ev
from awgbot.proto import events_load as el
from tests.archkit import PKG, ROOT

pytestmark = pytest.mark.unit

# мест выпуска без имени события: только убывает; ноль — когда названы все
UNNAMED_MAX = 0
AGENT = PKG / "agent"
# вызов emit с вариантом-переменной: (файл, выражение варианта) → почему литерала нет.
# Закрыт в обе стороны: строка, которой больше нечего прикрывать, — красная.
VARIABLE_VARIANT: Mapping[tuple[str, str], str] = {
    # сводка переноса хвоста (числом и сводное с заменённым): вид переноса (crash, c9, self, rearm, open)
    # называет зовущий — пять мест сборки сводки (хвост после аварии, правки бота на резерве, свой хвост
    # основы и гостя); у обоих событий те же пять вариантов, и адресат у всех один
    ("awgbot/agent/reserve/journal/tail_notes.py", "variant"): "вид переноса называет зовущий",
}
# сторона события области gateway по месту выпуска: сервер о своём слоте — server,
# шлюз о себе — gateway
SERVER_PLACES = ("awgbot/agent/slots/", "awgbot/domain/fleet/")
GATEWAY_PLACES = ("awgbot/agent/gw/", "awgbot/domain/gateway/", "awgbot/runtime/gwmail.py",
                  "awgbot/runtime/main/gateway.py", "awgbot/runtime/main/gwnobot.py",
                  # выход агента шлюза в Telegram через линк к резерву: пакет агента шлюза
                  # подмешивает его в прежнем слое шлюза (domain/gateway/reserve)
                  "awgbot/agent/channels/telegram/gwvia/")


Trees = list[tuple[str, ast.Module]]


def _trees(root: Path) -> Trees:
    return [(str(path.relative_to(ROOT)), ast.parse(path.read_text(encoding="utf-8")))
            for path in sorted(root.rglob("*.py"))]


def _planted(**sources: str) -> Trees:
    return [(path.replace("__", "/") + ".py", ast.parse(text)) for path, text in sources.items()]


def _called(node: ast.Call) -> str:
    fn = node.func
    return fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""


# ── уведомления прежнего вида ───────────────────────────────────────────────

def notification_calls(trees: Trees) -> list[tuple[str, int, ast.Call]]:
    return [(path, node.lineno, node) for path, tree in trees for node in ast.walk(tree)
            if isinstance(node, ast.Call) and _called(node) == "Notification"]


def notification_problems(trees: Trees) -> list[str]:
    bad = []
    for path, line, call in notification_calls(trees):
        for kw in call.keywords:
            if kw.arg == "kind":
                value = kw.value
                named = (isinstance(value, ast.Attribute) and value.attr in ev.CATALOG) or \
                        (isinstance(value, ast.Name) and (value.id in ev.CATALOG or value.id == "kind"))
                if not named:
                    bad.append(f"{path}:{line}: имя события — не константа каталога")
            if kw.arg == "variant" and isinstance(kw.value, ast.Constant):
                kinds = [k.value.attr for k in call.keywords
                         if k.arg == "kind" and isinstance(k.value, ast.Attribute)]
                if kinds and ev.problem(kinds[0], str(kw.value.value)) is not None:
                    bad.append(f"{path}:{line}: у {kinds[0]} нет варианта {kw.value.value!r}")
    return bad


def unnamed(trees: Trees) -> list[str]:
    return [f"{path}:{line}" for path, line, call in notification_calls(trees)
            if not any(kw.arg == "kind" for kw in call.keywords)]


def test_a_place_names_its_event_by_a_constant_of_the_catalog():
    bad = notification_problems(_trees(PKG))
    assert not bad, "\n".join(bad)


def test_the_number_of_unnamed_places_only_goes_down():
    left = unnamed(_trees(PKG))
    assert len(left) <= UNNAMED_MAX, (
        f"мест выпуска без имени события стало {len(left)} (потолок {UNNAMED_MAX}): новое уведомление "
        "называет своё событие аргументом kind")
    assert len(left) == UNNAMED_MAX, (
        f"названо ещё {UNNAMED_MAX - len(left)} — опусти потолок UNNAMED_MAX до {len(left)}")


def test_the_helper_refuses_a_note_without_a_name_and_a_pair_out_of_the_catalog():
    from awgbot.domain.services.types import Notification
    from tests import eventkit
    kind = next(k for k, v in ev.CATALOG.items() if v)
    good = Notification(7, "x", kind=kind, variant=ev.CATALOG[kind][0])
    assert eventkit.events([good]) == [(kind, ev.CATALOG[kind][0], 7)]
    assert eventkit.names([("notify", [good])]) == [ev.name(kind, ev.CATALOG[kind][0])]
    assert eventkit.to([good], kind) == [7] and eventkit.of([good], kind, "no_such_variant") == []
    with pytest.raises(AssertionError):
        eventkit.events([Notification(7, "x")])
    with pytest.raises(AssertionError):
        eventkit.events([Notification(7, "x", kind=kind, variant="no_such_variant")])


def test_the_notification_guards_see_planted_places():
    kind = next(k for k, v in ev.CATALOG.items() if v)
    good = f"Notification(1, 'x', kind=ev.{kind}, variant={ev.CATALOG[kind][0]!r})\n"
    assert not notification_problems(_planted(m=good)) and not unnamed(_planted(m=good))
    assert notification_problems(_planted(m=f"Notification(1, 'x', kind={kind!r})\n")), "имя строкой"
    assert notification_problems(_planted(m="Notification(1, 'x', kind=ev.evt_health_no_such_fact)\n"))
    assert notification_problems(_planted(m=f"Notification(1, 'x', kind=ev.{kind}, variant='no_such')\n"))
    assert unnamed(_planted(m="Notification(1, 'x')\n")) == ["m.py:1"]


# ── emit в модулях агента ────────────────────────────────────────────────────

@dataclass(frozen=True)
class Site:
    path: str
    line: int
    kind: str | None                  # None — имя не константа
    variant: str | None               # None — вариант не литерал
    variant_expr: str
    to: tuple[str, ...] | None        # None — адресаты не литералом или не названы


def _module_strings(tree: ast.Module) -> dict[str, str]:
    """Строковые константы модуля: `NAME = "…"` и `NAME: Final = "…"`."""
    out: dict[str, str] = {}
    for node in tree.body:
        target, value = None, None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and isinstance(value, ast.Constant) and isinstance(value.value, str):
            out[target.id] = value.value
    return out


def _kind(node: ast.expr | None, strings: Mapping[str, str]) -> str | None:
    if isinstance(node, ast.Attribute) and node.attr.startswith("evt_"):
        return node.attr
    if isinstance(node, ast.Name):
        if node.id.startswith("evt_"):
            return node.id
        return strings.get(node.id)
    return None


def _roles(node: ast.expr | None) -> tuple[str, ...] | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return (node.value,)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)) and all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
        return tuple(str(e.value) for e in node.elts if isinstance(e, ast.Constant))
    return None


def emit_sites(trees: Trees) -> list[Site]:
    out = []
    for path, tree in trees:
        strings = _module_strings(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _called(node) != "emit":
                continue
            kws = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            kind_node = node.args[0] if node.args else kws.get("kind")
            variant_node = node.args[1] if len(node.args) > 1 else kws.get("variant")
            if variant_node is None:
                variant: str | None = ""
            elif isinstance(variant_node, ast.Constant) and isinstance(variant_node.value, str):
                variant = variant_node.value
            else:
                variant = None
            out.append(Site(path, node.lineno, _kind(kind_node, strings), variant,
                            ast.unparse(variant_node) if variant_node is not None else "", _roles(kws.get("to"))))
    return out


def emit_problems(sites: Iterable[Site], records: Mapping[str, el.Record],
                  variable: Mapping[tuple[str, str], str]) -> list[str]:
    bad = []
    used: set[tuple[str, str]] = set()
    for s in sites:
        where = f"{s.path}:{s.line}"
        if s.kind is None:
            bad.append(f"{where}: имя события — не константа каталога")
            continue
        rec = records.get(s.kind)
        if rec is None:
            bad.append(f"{where}: события {s.kind} нет в каталоге")
            continue
        if s.variant is None:
            if (s.path, s.variant_expr) not in variable:
                bad.append(f"{where}: вариант {s.variant_expr!r} — не литерал и не в перечне VARIABLE_VARIANT")
            used.add((s.path, s.variant_expr))
            choices = rec.variants or ("",)
        elif rec.variants and s.variant not in rec.variants:
            bad.append(f"{where}: у {s.kind} нет варианта {s.variant!r} (перечень {rec.variants})")
            continue
        elif not rec.variants and s.variant:
            bad.append(f"{where}: у {s.kind} вариантов нет, а назван {s.variant!r}")
            continue
        else:
            choices = (s.variant,)
        if s.to is not None:
            # вариант переменной — роль годится, только если её допускает каждый вариант
            allowed = set.intersection(*(set(rec.resolved(v).audience) for v in choices))
            extra = sorted(set(s.to) - allowed)
            if extra:
                bad.append(f"{where}: адресаты {extra} вне записи {s.kind} (audience {sorted(allowed)})")
    bad += [f"{path}: вариант {expr!r} в перечне VARIABLE_VARIANT, а такого места нет"
            for path, expr in sorted(set(variable) - used)]
    return bad


def test_an_emit_in_the_agent_names_a_catalog_event_and_its_variant():
    bad = emit_problems(emit_sites(_trees(AGENT)), el.catalog(), VARIABLE_VARIANT)
    assert not bad, "\n".join(bad)


def test_the_guard_sees_the_action_log_emit_by_its_module_constant():
    sites = emit_sites(_trees(AGENT))
    trimmed = [s for s in sites if s.path == "awgbot/agent/kernel/actlog.py"]
    assert [(s.kind, s.variant) for s in trimmed] == [(ev.evt_service_action_log_trimmed, "")]
    without = {k: v for k, v in el.catalog().items() if k != ev.evt_service_action_log_trimmed}
    assert any("actlog.py" in p for p in emit_problems(trimmed, without, {})), "имени нет в каталоге — красное"


EMIT_CATALOG = '''
[evt_health_resource_high]
variants = ["cpu", "ram"]
audience = ["admin"]
[evt_health_resource_high.variant.ram]
audience = ["admin", "user"]
[evt_health_overheat]
'''


@pytest.mark.parametrize("source,clean", [
    ("x.emit(ev.evt_health_resource_high, 'ram', {}, to=['user'])\n", True),
    ("x.emit(ev.evt_health_resource_high, 'cpu', {}, to='admin')\n", True),
    ("x.emit(ev.evt_health_overheat)\n", True),
    ("EVT = 'evt_health_overheat'\nx.emit(EVT, '', {})\n", True),
    ("x.emit(kind=ev.evt_health_resource_high, variant='cpu')\n", True),
    ("x.emit('evt_health_overheat')\n", False),
    ("x.emit(ev.evt_health_no_such_fact)\n", False),
    ("EVT = 'evt_health_no_such_fact'\nx.emit(EVT)\n", False),
    ("x.emit(ev.evt_health_resource_high, 'gpu')\n", False),
    ("x.emit(ev.evt_health_resource_high)\n", False),
    ("x.emit(ev.evt_health_overheat, 'cpu')\n", False),
    ("x.emit(ev.evt_health_resource_high, which)\n", False),
    ("x.emit(ev.evt_health_resource_high, 'cpu', {}, to=['user'])\n", False),
    ("x.emit(ev.evt_health_overheat, '', {}, to=['admin'])\n", False),
])
def test_the_emit_guard_sees_planted_places(source, clean):
    problems = emit_problems(emit_sites(_planted(m=source)), el.parse(EMIT_CATALOG), {})
    assert (not problems) is clean, problems


def test_a_variable_variant_passes_only_by_the_closed_list_and_the_list_closes_both_ways():
    records = el.parse(EMIT_CATALOG)
    sites = emit_sites(_planted(m="x.emit(ev.evt_health_resource_high, which, {}, to=['admin'])\n"))
    listed = {("m.py", "which"): "DUMMY: вариант выбирает таблица соответствий"}
    assert not emit_problems(sites, records, listed)
    assert emit_problems([], records, listed), "строка перечня без места — красная"
    wide = emit_sites(_planted(m="x.emit(ev.evt_health_resource_high, which, {}, to=['user'])\n"))
    assert emit_problems(wide, records, listed), "роль одного варианта не годится переменному варианту"


# ── сторона событий шлюза ────────────────────────────────────────────────────

def side_problems(trees: Trees, records: Mapping[str, el.Record]) -> list[str]:
    bad = []
    for path, tree in trees:
        if path.startswith(("awgbot/proto/", "awgbot/render/")):    # шаблоны называют событие, не выпускают его
            continue
        named = {node.attr if isinstance(node, ast.Attribute) else node.id for node in ast.walk(tree)
                 if isinstance(node, (ast.Attribute, ast.Name))}
        for kind in sorted(k for k in named if k in records and records[k].side):
            side = ("server" if path.startswith(SERVER_PLACES) else
                    "gateway" if path.startswith(GATEWAY_PLACES) else "")
            if not side:
                bad.append(f"{path}: событие {kind} выпускается вне мест с известной стороной")
            elif records[kind].side != side:
                bad.append(f"{path}: событие {kind} записано стороной {records[kind].side}, а место — {side}")
    return bad


def test_a_gateway_event_is_recorded_with_the_side_of_its_place():
    bad = side_problems(_trees(PKG), el.catalog())
    assert not bad, "\n".join(bad)


def test_the_side_guard_sees_a_planted_place():
    records = el.parse('[evt_gateway_x_down]\nside = "gateway"\n[evt_gateway_x_up]\nside = "server"\n')
    assert not side_problems(_planted(awgbot__agent__gw__m="ev.evt_gateway_x_down\n"), records)
    assert not side_problems(_planted(awgbot__agent__slots__m="ev.evt_gateway_x_up\n"), records)
    assert side_problems(_planted(awgbot__agent__slots__m="ev.evt_gateway_x_down\n"), records)
    assert side_problems(_planted(awgbot__agent__gw__m="ev.evt_gateway_x_up\n"), records)
    assert side_problems(_planted(awgbot__agent__other__m="ev.evt_gateway_x_up\n"), records), "место без стороны"
