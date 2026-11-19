"""Замер через таблицу запасного слота (`probe_via`) — для резерва, исполняющего порт `Spare.verdict`: тот же зонд,
что у слотов шлюзов; метка — названная или метка доступа; у запасного — короткий срок; ответ — вердикт.

Цена ошибки: резерв замеряет свой запасной слот не той меткой (путём трафика пользователей вместо таблицы слота) и
видит «в порядке», когда запасной путь мёртв, — переезд опирается на путь, которого нет; длинный срок замера
запасного держит такт резерва десятки секунд; «шлюз отвечает, наружу нет» неотличимо от «молчит».
"""
from __future__ import annotations

from awgbot.agent.routing.model import PROBE_TRY_S

from ._make import FWMARK, two


def _probes(w) -> list[dict]:
    return [args for op, args in w.route.journal if op == "route.probe"]


def test_without_a_mark_the_probe_goes_by_the_access_mark_with_the_full_term(make):
    w = two(make, alive=(1, 2))
    w.route.journal.clear()
    got = w.rt.probe_via("awg-pair", None, False)
    assert got == "ok", "путь трафика пользователей жив, а замер говорит иное"
    probes = _probes(w)
    assert probes, "замер не дошёл до зонда службы хоста"
    assert {p["mark"] for p in probes} == {FWMARK}, f"без метки замер шёл не меткой доступа: {probes}"
    assert {p["timeout"] for p in probes} == {PROBE_TRY_S}, f"срок попытки замера — не {PROBE_TRY_S} с: {probes}"


def test_a_named_mark_is_used_and_standby_shortens_the_term(make):
    w = two(make, alive=(1, 2))
    w.route.journal.clear()
    got = w.rt.probe_via("awg-pair", 1 << 2, True)
    assert got == "ok"
    probes = _probes(w)
    assert probes and {p["mark"] for p in probes} == {1 << 2}, f"замер шёл не названной меткой: {probes}"
    assert all(0 < p["timeout"] < PROBE_TRY_S for p in probes), f"срок замера запасного не короче обычного: {probes}"


def test_the_named_mark_decides_not_the_access_path(make):
    """Путь пользователей жив (слот 1), а таблица слота 2 — нет: замер меткой слота 2 не «в порядке»."""
    w = two(make, alive=(1, 2))
    w.route.alive = {1}
    w.link_shake = None                                   # рукопожатия линка не было
    assert w.rt.probe_via("awg-pair", 1 << 2, True) == "down", "мёртвый запасной путь признан живым путём доступа"


def test_a_live_handshake_without_passage_is_path(make):
    """Зонд не прошёл, а рукопожатие линка свежее — «шлюз отвечает, наружу нет», а не «молчит»."""
    w = two(make, alive=(1, 2))
    w.route.alive = {1}
    w.link_shake = 0
    assert w.rt.probe_via("awg-pair", 1 << 2, True) == "path"
