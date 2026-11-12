"""gwmail.py — приёмник уведомлений шлюза без бота.

Чата у такого шлюза нет. Критичное администратору (правило — `common/alertmail`,
то же, что у запасного канала бота) уходит письмом на ящик шлюза, когда ящик
настроен и прямой выход наружу есть; остальное — строкой журнала (вид события и
начало текста без разметки). Переключатель «письмом, когда Telegram недоступен»
здесь не действует: у шлюза без бота письмо — основной канал, и при выключенном по
умолчанию переключателе не ушло бы ни одно.

Письмо не ушло (выхода нет, сервер почты отказал) — уведомление ждёт в памяти
процесса и повторяется на такте монитора; на диск очередь не пишется: после
перезапуска монитор сам соберёт алерт заново, пока его не подтвердит доставка.
Очередь — не больше `KEEP`, старое вытесняется строкой журнала. Тот же текст
второй раз в очередь не встаёт: монитор строит алерт каждый такт, пока он не
доставлен. Ящик не настроен — письму идти некуда: строка журнала, в очередь не
кладётся.

Подтверждение доставки (`on_sent` уведомления) зовётся, когда письмо ушло или
уведомление записано в журнал — журнал и есть его место у шлюза без бота; у
критичного, которое не ушло, — не зовётся.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from awgbot.common.alertmail import by_mail

log = logging.getLogger("awgbot.gwmail")

KEEP = 50                              # уведомлений в очереди повтора, не больше
HEAD = 200                             # знаков начала текста в строке журнала
_TAG = re.compile(r"<[^>]+>")


def head(text: str) -> str:
    """Начало текста без разметки Telegram, одной строкой, не длиннее `HEAD`."""
    return " ".join(html.unescape(_TAG.sub("", str(text or ""))).split())[:HEAD]


@dataclass
class _Held:
    kind: str
    confirm: list[Callable[[], Any]] = field(default_factory=list)


class Mailbox:
    """Доставка уведомлений шлюза без бота. `services` — сервисы шлюза: ящик
    (`email_configured`, `email_send_alert`) и проба выхода (`egress_probe`)."""

    def __init__(self, services: Any) -> None:
        self._s = services
        self._held: "OrderedDict[str, _Held]" = OrderedDict()

    # ── входы ────────────────────────────────────────────────────────────────

    async def deliver(self, notes: Iterable[Any] | None) -> None:
        """Пачка уведомлений (`Notification`) — по одному, по правилу шапки."""
        for n in notes or []:
            try:
                await self._one(str(n.text or ""), critical=by_mail(bool(getattr(n, "critical", False)), n.tg_id),
                                kind=_kind(n), on_sent=getattr(n, "on_sent", None))
            except Exception as e:                       # noqa: BLE001 — одно не должно сорвать остальные
                log.warning("уведомление шлюза не обработано: %s", e)

    async def say(self, text: str, *, silent: bool = False) -> None:
        """Строка администратору без события (клиент канала, итоги старта): по правилу
        письма она не критична — в журнал. `silent` — подпись крючка канала."""
        await self._one(text, critical=False, kind="", on_sent=None)

    async def resend(self) -> None:
        """Такт монитора: неушедшие письма — ещё раз, по порядку постановки."""
        if not self._held:
            return
        if not await asyncio.to_thread(self._s.email_configured):
            # ящик сняли, пока письма ждали: идти им больше некуда — как у нового уведомления
            while self._held:
                text, held = self._held.popitem(last=False)
                log.warning("ящик шлюза не настроен — уведомление не доставлено (%s): %s",
                            held.kind or "без вида", head(text))
            return
        if await asyncio.to_thread(self._s.egress_probe) is None:
            log.info("прямого выхода наружу нет — письма в очереди (%s) ждут следующего такта", len(self._held))
            return
        for text in list(self._held):
            held = self._held[text]
            if await self._mail(text, held.kind):
                self._held.pop(text, None)
                for fn in held.confirm:
                    await _confirm(fn)

    def pending(self) -> int:
        """Сколько писем ждёт повтора."""
        return len(self._held)

    # ── доставка ─────────────────────────────────────────────────────────────

    async def _one(self, text: str, *, critical: bool, kind: str, on_sent: Any) -> None:
        if not critical:
            log.info("уведомление шлюза (%s): %s", kind or "без вида", head(text))
            await _confirm(on_sent)
            return
        if text in self._held:                           # уже ждёт повтора — второй раз не ставим
            if on_sent is not None:
                self._held[text].confirm.append(on_sent)
            return
        if not await asyncio.to_thread(self._s.email_configured):
            log.warning("ящик шлюза не настроен — уведомление не доставлено (%s): %s", kind or "без вида",
                        head(text))
            return
        sent = False
        if await asyncio.to_thread(self._s.egress_probe) is None:
            log.warning("прямого выхода наружу нет — письмо отложено до такта монитора (%s)", kind or "без вида")
        else:
            sent = await self._mail(text, kind)
        if sent:
            await _confirm(on_sent)
            return
        self._hold(text, kind, on_sent)

    async def _mail(self, text: str, kind: str) -> bool:
        try:
            await asyncio.to_thread(self._s.email_send_alert, text)
        except Exception as e:                           # noqa: BLE001 — сервер почты, сеть: повтор на такте
            log.warning("письмо шлюза не ушло (%s): %s — повторю на такте монитора", kind or "без вида", e)
            return False
        log.info("уведомление шлюза ушло письмом (%s)", kind or "без вида")
        return True

    def _hold(self, text: str, kind: str, on_sent: Any) -> None:
        self._held[text] = _Held(kind, [on_sent] if on_sent is not None else [])
        while len(self._held) > KEEP:
            old, gone = self._held.popitem(last=False)
            log.warning("очередь писем шлюза полна — вытеснено старое уведомление (%s): %s",
                        gone.kind or "без вида", head(old))


def _kind(n: Any) -> str:
    kind, variant = str(getattr(n, "kind", "") or ""), str(getattr(n, "variant", "") or "")
    return f"{kind}.{variant}" if kind and variant else kind


async def _confirm(on_sent: Any) -> None:
    """Подтвердить доставку отправителю (как у бота: отказ подтверждения — в журнал)."""
    if on_sent is None:
        return
    try:
        await asyncio.to_thread(on_sent)
    except Exception as e:                               # noqa: BLE001
        log.warning("доставка уведомления шлюза не подтверждена: %s", e)
