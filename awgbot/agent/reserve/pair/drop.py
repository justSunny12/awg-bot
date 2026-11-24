"""drop.py — снятие пары и такт сопряжения: «🗑 Удалить резерв» (`unpair`), `gone` второй стороны, такт
`reserve.invite` (срок приглашения, направления, неподтверждённая пара).

Удаление — одна фиксация: переход `pair`, строка пары, ключи, роль администратора второго сервера, состояние соседей
(кроме настройки DNS-записи и месячных итогов трафика), строки всех автоматов (`Engine.clear_pair`). Слово `gone`
второй стороне говорится до перехода — после него линка и сессии уже не будет; ответа не ждём, сессии нет — пара
снимается всё равно (вторая сторона снимет свою по сроку подтверждения либо руками). После фиксации — РФ-доступ через
второй сервер и файервол; стороны зоны, зона (если в ней гость второй стороны или пересылка его хвоста) и линк —
действиями автомата по порядку. Пока мои пользователи у второго сервера или его у меня — отказ (у `gone` и такта —
строка журнала, пара остаётся); слово `gone` в ответ на `gone` не говорится.
"""
from __future__ import annotations

import logging
import sqlite3

from awgbot.agent.reserve.fsm.views import BackView, InView, OutView
from awgbot.agent.reserve.model import PeerName
from awgbot.agent.reserve.pair._ctx import Ctx, NotMine, sent
from awgbot.agent.reserve.pair.model import CONFIRM_S, PairRefused, UnpairBy
from awgbot.agent.wire.pair.words import Gone

log = logging.getLogger("awgbot.agent.reserve")


class Drop:
    def __init__(self, c: Ctx) -> None:
        self._c = c
        self._kept = ""                                   # о какой неподтверждённой паре уже сказано «не снята»

    def standing(self) -> tuple[bool, bool]:
        """(мои пользователи не дома, его пользователи у меня) — по проекциям хода; автомата нет — нет."""
        e = self._c.engine
        near = frozenset(r.machine for r in e.rows())
        away = hosting = False
        if "out" in near:
            back = e.view(BackView) if "back" in near else None
            away = e.view(OutView).state != "home" or (
                back is not None and back.state not in ("idle", "relaying", "forced"))
        if "in" in near:
            hosting = e.view(InView).state not in ("idle", "relaying")
        return away, hosting

    def _refuse_moved(self, peer: PeerName) -> None:
        away, hosting = self.standing()
        if away:
            raise PairRefused("away", peer=peer)
        if hosting:
            raise PairRefused("hosting", peer=peer)

    def _drop(self, kind: str, body: object) -> str:
        """Переход удаления и всё, что снимается с парой, одной фиксацией; пустой ответ — перехода нет, ничего не
        записано."""
        c = self._c
        busy = c.zone_busy()

        def step(cur: sqlite3.Cursor) -> str:
            rid = sent(c.send(kind, body, cur))           # сначала переход: его снимок фактов читает строку пары
            c.drop_pair(cur)
            return rid
        try:
            with c.memory.zone_hint(busy):
                return c.in_tx(step)
        finally:
            c.settle()

    def _say_gone(self, peer: PeerName) -> None:
        c = self._c
        try:
            told = c.say(Gone())
        except Exception as e:                            # noqa: BLE001 — удаление пары важнее слова о нём
            log.warning("резерв: слово gone для «%s» не сказано: %s", peer, type(e).__name__)
            return
        if not told:
            log.info("резерв: слово gone для «%s» не ушло — сессии нет", peer)

    def unpair(self, by: UnpairBy = "button") -> PeerName:
        c = self._c
        peer = c.store.peer()
        if peer is None:
            raise PairRefused("no_pair")
        self._refuse_moved(peer.name)
        self._say_gone(peer.name)
        if not self._drop("button:unpair", by):
            # между проверкой и записью состояние сменилось: отказ — по нынешнему
            now = c.store.peer()
            if now is None:
                raise PairRefused("no_pair")
            self._refuse_moved(now.name)
            log.error("резерв: пара с «%s» не снята — автомат пары в состоянии %s", now.name, c.row().state)
            raise NotMine("button:unpair")
        log.info("резерв: пара с «%s» снята (%s)", peer.name, by)
        return peer.name

    def peer_gone(self) -> None:
        c = self._c
        peer = c.store.peer()
        if peer is None:
            return                                        # позднее `gone` после снятия — не о ком
        if self._drop("word:peer_gone", Gone()):
            log.warning("резерв: «%s» снял пару — пара снята и здесь", peer.name)
        else:
            log.warning("резерв: «%s» снял пару посреди переезда — пару не снимаю", peer.name)

    def _unconfirmed(self) -> None:
        c = self._c
        peer = c.store.peer()
        name = peer.name if peer is not None else "?"
        away, hosting = self.standing()
        if not away and not hosting and self._drop("tick:pair_confirm", None):
            self._kept = ""
            log.warning("резерв: пара с «%s» не подтвердилась сессией за %d с — снята", name, CONFIRM_S)
        elif self._kept != name:                          # такт — раз в минуту: о неснятой паре говорим один раз
            self._kept = name
            if away or hosting:
                log.warning("резерв: неподтверждённая пара с «%s» не снята — мои пользователи у второго сервера или "
                            "его у меня", name)
            else:
                log.warning("резерв: неподтверждённая пара с «%s» не снята — переход не лёг", name)

    def tick(self) -> None:
        c = self._c
        try:
            c.send("tick:invite")
            row = c.row()
            d = c.data(row)
            if row.state == "linked" and not d.confirmed and c.reader.passed(d.linked, CONFIRM_S):
                self._unconfirmed()
        finally:
            # приглашение мог закрыть сам движок (исход снятия линка, срок закрытия): секретам его сопряжения незачем
            # жить дольше такта
            c.settle()


__all__ = ["Drop"]
