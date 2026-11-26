"""gw_views.py — память взглядов голосующих о своей линии со слов: слово `qview` канала шлюза, блок `quo` его снимка
и слово `qview` второго сервера по каналу пары (взгляд его голосующего — под узлом его сервера).

Взгляд лежит под ключом (узел, цель): цель `h` — о сервере линии, `r` — о его клоне у второго сервера. Снимок несёт
только цель `h` и слова канала не перебивает, пока взгляд в нём тот же: слово канала свежее и несёт справку ответчика.
Закрытие сессии шлюза взглядов не стирает — показ держит последнее; живость канала спрашивают отдельно (`alive`).
Память — процесса: после перезапуска пуста, базы тело не трогает.

Строка пары и часы читаются вне замка памяти; под замком нет ни соседа, ни журнала.
"""
from __future__ import annotations

import logging
import threading

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.serve_model import GwView
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum.nodes import Node, Side, gateway_node, other_side, server_node
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.words import VIEWS, QView, Target

log = logging.getLogger("awgbot.agent.reserve")


class GwViews:
    def __init__(self, store: PairStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._lock = threading.Lock()
        self._views: dict[tuple[Node, Target], GwView] = {}
        self._open: set[int] = set()

    def _side(self) -> Side | None:
        peer = self._store.peer()
        if peer is None:
            return None
        side: Side = "a" if peer.role == "inviter" else "b"
        return side

    # ── сессии шлюзов ────────────────────────────────────────────────────────
    def opened(self, slot: int) -> None:
        with self._lock:
            self._open.add(int(slot))

    def closed(self, slot: int) -> None:
        with self._lock:
            self._open.discard(int(slot))

    def alive(self, slot: int) -> bool:
        with self._lock:
            return int(slot) in self._open

    # ── слова ────────────────────────────────────────────────────────────────
    def word(self, slot: int, v: QView) -> bool:
        """Слово `qview` своего шлюза; `False` — не взято (пары нет, чужая линия, слот вне плана узлов)."""
        side = self._side()
        if side is None:
            return False
        if v.l != side:
            log.warning("%s slot=%s l=%s", "gwview_line", slot, v.l)
            return False
        try:
            node = gateway_node(side, slot)
        except ValueError:
            log.warning("%s slot=%s", "gwview_slot", slot)
            return False
        view = GwView(w=v.w, since=v.since, e=v.e, g=v.g, at=self._clock.moment(), via="link", i=v.i)
        with self._lock:
            self._views[(node, v.t)] = view
        return True

    def pair_word(self, v: QView) -> bool:
        """Слово `qview` второй стороны по каналу пары — взгляд её голосующего о моём боте; `False` — не взято (пары
        нет, чужая линия либо взгляд не на сервер линии). Лежит под узлом её сервера той же записью, что слова
        шлюзов. О чужой линии строки нет: её пишет таблица слов."""
        side = self._side()
        if side is None or v.l != side or v.t != "h":
            return False
        view = GwView(w=v.w, since=v.since, e=v.e, g=v.g, at=self._clock.moment(), via="link", i=v.i)
        with self._lock:
            self._views[(server_node(other_side(side)), "h")] = view
        return True

    def snap(self, slot: int, quo: QuoSnap | None) -> bool:
        """Блок `quo` снимка шлюза (цель `h`); `False` — память не изменилась. Журнала нет: снимки идут часто."""
        if quo is None:
            return False
        w = _view(quo.w)
        if w is None:
            return False
        side = self._side()
        if side is None:
            return False
        try:
            node = gateway_node(side, slot)
        except ValueError:
            return False
        at = self._clock.moment()
        with self._lock:
            had = self._views.get((node, "h"))
            if had is not None and had.w == w:
                # слово канала с тем же взглядом свежее снимка; тот же снимок момент приёма не двигает
                if had.via == "link" or (had.since, had.e, had.g) == (quo.since, quo.e, quo.g):
                    return False
            self._views[(node, "h")] = GwView(w=w, since=quo.since, e=quo.e, g=quo.g, at=at, via="snap", i=None)
        return True

    # ── чтения ───────────────────────────────────────────────────────────────
    def get(self, node: Node, target: Target = "h") -> GwView | None:
        with self._lock:
            return self._views.get((node, target))

    def all(self) -> dict[tuple[Node, Target], GwView]:
        with self._lock:
            return dict(self._views)

    def forget(self) -> None:
        """Пары больше нет: взгляды и открытые сессии — прочь."""
        with self._lock:
            self._views.clear()
            self._open.clear()


def _view(w: str) -> View | None:
    for known in VIEWS:
        if known == w:
            return known
    return None


__all__ = ["GwViews"]
