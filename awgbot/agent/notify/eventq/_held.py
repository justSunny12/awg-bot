"""_held.py — правило «диалог открыт»: какие строки интерфейсу Telegram пока не отдаются.

Нет отметки «диалог открыт» у нынешнего адаптера — строка ждёт. Адресат строки — названный
участник; у роли без участника — её нынешние держатели (администратор, администратор второго
сервера). Строка не отдаётся, если ни у одной привязки Telegram адресата (у роли — ни у одного
держателя) отметка `seen_by` не равна нынешнему адаптеру (`Dialog.adapter()`): пустая отметка —
«боту не писал», отметка другого адаптера — «писал прежнему боту», привязок Telegram нет — отметки
нет тоже. Строка ждёт по своему сроку и уходит, когда `identity.seen` поставит отметку нынешнего
адаптера: коммит `identity` — повод ожидания очереди. Адаптера нет или он себя не назвал — правило
не действует.

Не прочитать адаптер или адресата — строка ждёт («не узнать» — не «можно»): отданная строка
адресату без открытого диалога Telegram отвергнет, и она пропадёт до срока.
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.notify.eventq.api import Dialog
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To

log = logging.getLogger("awgbot.agent.eventq")

TELEGRAM: Final = "telegram"


class Held:
    """Правило «диалог открыт» над чтениями `identity` и портом `Dialog`."""

    def __init__(self, identity: identity_api.Api, dialog: Bind[Dialog]) -> None:
        self._identity: Final = identity
        self._dialog: Final = dialog

    def rule(self) -> Callable[[To], bool] | None:
        """Признак «строка этому адресату ждёт» на одну выдачу; `None` — правило не действует."""
        if not self._dialog.bound:
            return None
        try:
            adapter = self._dialog.get().adapter()
        except Exception as e:                           # noqa: BLE001 — не узнать адаптер: строки ждут
            log.warning("правило «диалог открыт»: адаптер не прочитан (%s) — строки ждут", e)
            return lambda to: True
        if adapter is None:
            return None
        known: dict[To, bool] = {}

        def held(to: To) -> bool:
            if to not in known:
                known[to] = not any(b.provider == TELEGRAM and b.seen_by == adapter
                                    for p in self._people(to) for b in p.bindings)
            return known[to]
        return held

    def _people(self, to: To) -> list[Participant]:
        try:
            if to.participant is not None:
                return [self._identity.get(to.participant)]
            if to.role == "admin":
                found = self._identity.admin()
            elif to.role == "peer_admin":
                found = self._identity.peer_admin()
            else:
                found = None
        except ApiError:
            return []                                   # адресата нет — отметки нет тоже
        except Exception as e:                          # noqa: BLE001 — не узнать адресата: строка ждёт
            log.warning("правило «диалог открыт»: адресат %s не прочитан (%s) — строка ждёт", to.role, e)
            return []
        return [found] if found is not None else []


__all__ = ["Held"]
