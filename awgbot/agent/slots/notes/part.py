"""part.py — часть уведомлений шлюза (`_ports.Words`): слово `note` → строка очереди сервера → ответ `note_ack`.

Шлюз везёт серверу свои события администратору (`gw.notes` шлюза) только в обычной сессии пригодного слота: сессия
сопряжения и слот чужой линии слова не доносят (канал отдаёт его частям только там). Слово ложится в очередь
событий сервера — `notify.eventq.adopt` со слотом сессии (не из слова) и ключом повтора шлюза `<n>@<at>` (номер
строки очереди шлюза и её момент по часам шлюза; откат шлюза к снимку выдаёт номера заново — момент различает
строки). Ответ — эхо ключа (`n`, `at`) после записи строки (приём пишет своей транзакцией и ответ уходит после
её коммита):
- `ok` — строка легла, такой ключ уже принят или такое же событие ещё ждёт администратора (`put`, `known`,
  `same`): повтор слова (обрыв до ответа, новая сессия) второй строки не даёт;
- отказ `full` — событий слота уже ждёт потолок очереди (`full`): строка остаётся у шлюза, он пришлёт её позже;
- отказ `form` — слово не годится приёму (номер меньше 1, возраст меньше нуля, срок меньше секунды, ключ длиннее
  предела, отказ приёма `invalid{form}`): шлюз снимает строку, очередь идёт дальше.
Обязательное поле не по форме провода — слово отброшено каналом строкой журнала, ответа нет (так с любым словом;
шлюз той же линии собирает слово теми же формами). Сбой приёма (база) — отказ сессии: шлюз придёт снова и повторит
неподтверждённое. Своей памяти у части нет.
"""
from __future__ import annotations

import json
import logging
from typing import Final, Sequence

from awgbot.agent.notify.eventq.model import FORM
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire.gwchan.kinds import Body, Json, Message
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")

KINDS: Final = frozenset({"note"})
KEY_MAX: Final = 64                              # ключ повтора источника (`eventq.model.SourceKey`)
FULL: Final = "full"


def key(n: int, at: str) -> str:
    """Ключ повтора строки шлюза: номер строки и её момент по часам шлюза."""
    return f"{n}@{at}"


class Notes:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def kinds(self) -> frozenset[str]:
        return KINDS

    def opened(self, slot: SlotId, hello: Message) -> Sequence[Out]:
        return ()

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        b = msg.body
        echo: dict[str, Json] = {"n": b["n"], "at": b["at"]}
        why = self._take(slot, b)
        return (("note_ack", {**echo, "ok": not why, **({"why": why} if why else {})}),)

    def closed(self, slot: SlotId) -> None:
        return None

    def _take(self, slot: SlotId, b: Body) -> str:
        """Принять слово; ответ — причина отказа (пусто — принято)."""
        n, age, left, actions = b["n"], b["age"], b.get("left"), b["actions"]
        k = key(n, str(b["at"])) if isinstance(n, int) else ""
        if not (isinstance(n, int) and n >= 1 and isinstance(age, int) and age >= 0
                and (left is None or isinstance(left, int) and left >= 1) and len(k) <= KEY_MAX):
            log.info("slots: слот %s прислал уведомление не по форме (номер, возраст, срок или ключ) — отказ", slot)
            return FORM
        try:
            got = self._ctx.eventq.adopt(int(slot), k, str(b["kind"]), str(b["variant"]),
                                         json.dumps(b["fields"], ensure_ascii=False, sort_keys=True), age=age,
                                         left=left, quiet=b["quiet"] is True,
                                         actions=[str(a) for a in actions] if isinstance(actions, list) else [])
        except ApiError as e:
            if e.name != "invalid":
                raise
            log.info("slots: слот %s — уведомление %s не принято очередью: %s", slot, str(b["kind"])[:64],
                     e.data.get("why", FORM))
            return FORM
        if got == FULL:
            log.info("slots: у слота %s ждёт потолок уведомлений — шлюз пришлёт позже", slot)
            return FULL
        return ""


__all__ = ["KEY_MAX", "KINDS", "Notes", "key"]
