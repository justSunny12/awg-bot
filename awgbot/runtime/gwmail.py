"""gwmail.py — приёмник уведомлений шлюза без бота.

Чата у такого шлюза нет. Критичное администратору (правило — `common/alertmail`,
то же, что у запасного канала бота) уходит письмом на ящик шлюза, когда ящик
настроен и прямой выход наружу есть; остальное — строкой журнала (вид события и
начало текста без разметки). Переключатель «письмом, когда Telegram недоступен»
здесь не действует: у шлюза без бота письмо — основной канал, и при выключенном по
умолчанию переключателе не ушло бы ни одно. Тема письма поэтому о Telegram не
говорит — она называет шлюз (`alert_letter` с причиной «шлюз без бота»).

Письмо не ушло (выхода нет, сервер почты отказал) — уведомление встаёт в очередь
и повторяется на такте монитора. Очередь лежит в состоянии шлюза одним ключом
(`QUEUE_KEY`: список записей текст, вид, момент постановки) и переживает
перезапуск: итог обновления и отката, конец пробы файервола, отказ применения
документа второй раз никто не соберёт — в памяти процесса они пропадали бы молча.
Тревоги монитора (виды тревог его серий замеров подряд) — наоборот: при загрузке
они снимаются строкой журнала с числом. Монитор пересобирает тревогу сам, пока
беда длится, а поднятая после перезапуска запись ушла бы письмом и тогда, когда
беды уже нет, — без отбоя и без отметки «тревога показана». Ключ пишется при
каждой постановке, снятии и вытеснении; отказ записи — строка журнала, доставка
идёт по памяти. Серверу ключ не едет: это доставка этого хоста, а не его настройки.
Письмо, ушедшее с такта повтора, называет в теле момент постановки в очередь:
момент отправки в его подписи — уже не момент события.

Пределы очереди: не больше `KEEP` записей — старое вытесняется строкой журнала;
текст записи не длиннее `TEXT_MAX` — длиннее обрезается при постановке строкой
журнала; запись старше `MAX_AGE_S` снимается при загрузке и на такте повтора
строкой журнала — письмо о беде трёхдневной давности уже не помогает, а шлюз,
долго живущий без выхода, иначе копил бы его вечно. Тот же текст второй раз в
очередь не встаёт: монитор строит алерт каждый такт, пока он не доставлен, — и
после перезапуска тоже: пересобранный текст застаёт загруженную запись. Ящик не
настроен — письму идти некуда: строка журнала, в очередь не кладётся.

Подтверждение доставки (`on_sent` уведомления) зовётся, когда письмо ушло или
уведомление записано в журнал — журнал и есть его место у шлюза без бота; у
критичного, которое не ушло, — не зовётся. На диск подтверждения не кладутся:
отправитель живёт в процессе, и после перезапуска его подтверждение приходит
вместе с пересобранным текстом и прикрепляется к загруженной записи. Тревога
монитора, ждущая в очереди, держит одно подтверждение: каждый такт пересобирает
её с новым (та же отметка «тревога показана»), и оно заменяет прежнее — иначе за
сутки без почты по доставке подряд шли бы сотни одинаковых записей состояния.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from awgbot.agent.gw.mon._alerts import _STREAK_EVENTS
from awgbot.common.alertmail import WHY_GW_NOBOT, by_mail
from awgbot.util import timeutil

log = logging.getLogger("awgbot.gwmail")

KEEP = 50                              # уведомлений в очереди повтора, не больше
HEAD = 200                             # знаков начала текста в строке журнала
TEXT_MAX = 4000                        # знаков текста записи очереди, не больше
MAX_AGE_S = 72 * 3600                  # запись очереди старше — снимается
QUEUE_KEY = "gw_mail_queue"            # очередь неушедших писем в состоянии шлюза
_TAG = re.compile(r"<[^>]+>")
# тревоги серий монитора: пока беда длится, он строит их каждый такт сам
_MONITOR_KINDS = frozenset(on for on, _off, _variant in _STREAK_EVENTS.values())


def _monitor(kind: str) -> bool:
    """Вид записи (`событие` или `событие.вариант`) — тревога серии монитора."""
    return kind.split(".", 1)[0] in _MONITOR_KINDS


def head(text: str) -> str:
    """Начало текста без разметки Telegram, одной строкой, не длиннее `HEAD`."""
    return " ".join(html.unescape(_TAG.sub("", str(text or ""))).split())[:HEAD]


@dataclass
class _Held:
    kind: str
    at: str                                              # момент постановки, ISO
    confirm: list[Callable[[], Any]] = field(default_factory=list)


class Mailbox:
    """Доставка уведомлений шлюза без бота. `services` — сервисы шлюза: ящик
    (`email_configured`, `email_send_alert`), проба выхода (`egress_probe`) и
    состояние (`db.get_state`, `db.set_state`) — для очереди."""

    def __init__(self, services: Any) -> None:
        self._s = services
        self._held: "OrderedDict[str, _Held]" = OrderedDict()
        self._save_lock = asyncio.Lock()
        self._load()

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
        if self._expire():
            await self._save()
            if not self._held:
                return
        if not await asyncio.to_thread(self._s.email_configured):
            # ящик сняли, пока письма ждали: идти им больше некуда — как у нового уведомления
            while self._held:
                text, held = self._held.popitem(last=False)
                log.warning("ящик шлюза не настроен — уведомление не доставлено (%s): %s",
                            held.kind or "без вида", head(text))
            await self._save()
            return
        if await asyncio.to_thread(self._s.egress_probe) is None:
            log.info("прямого выхода наружу нет — письма в очереди (%s) ждут следующего такта", len(self._held))
            return
        for text in list(self._held):
            # запись могла уйти, пока такт ждал записи состояния (вытеснена новой постановкой)
            waiting = self._held.get(text)
            if waiting is None:
                continue
            if await self._mail(text, waiting.kind, queued=waiting.at):
                self._held.pop(text, None)
                # снятие — на диск сразу: перезапуск посреди такта не пошлёт ушедшее второй раз
                await self._save()
                for fn in waiting.confirm:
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
        held = self._held.get(text[:TEXT_MAX])
        if held is not None:                             # уже ждёт повтора — второй раз не ставим
            if on_sent is not None:
                if _monitor(kind):
                    held.confirm = [on_sent]             # такт монитора: та же отметка, одна на тревогу
                else:
                    held.confirm.append(on_sent)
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
        await self._save()

    async def _mail(self, text: str, kind: str, *, queued: str = "") -> bool:
        """Письмо; `queued` — момент постановки в очередь (ISO) у письма с такта повтора."""
        extra = {"queued": queued} if queued else {}
        try:
            await asyncio.to_thread(self._s.email_send_alert, text, why=WHY_GW_NOBOT, **extra)
        except Exception as e:                           # noqa: BLE001 — сервер почты, сеть: повтор на такте
            log.warning("письмо шлюза не ушло (%s): %s — повторю на такте монитора", kind or "без вида", e)
            return False
        log.info("уведомление шлюза ушло письмом (%s)", kind or "без вида")
        return True

    def _hold(self, text: str, kind: str, on_sent: Any) -> None:
        if len(text) > TEXT_MAX:
            log.warning("уведомление длиннее %s знаков — в очереди писем шлюза обрезано (%s): %s",
                        TEXT_MAX, kind or "без вида", head(text))
            text = text[:TEXT_MAX]
        self._held[text] = _Held(kind, timeutil.now_iso(), [on_sent] if on_sent is not None else [])
        while len(self._held) > KEEP:
            old, gone = self._held.popitem(last=False)
            log.warning("очередь писем шлюза полна — вытеснено старое уведомление (%s): %s",
                        gone.kind or "без вида", head(old))

    def _expire(self) -> bool:
        """Снять записи старше `MAX_AGE_S` (момент не разобрать — тоже: такой записи не
        с чем сравнить срок). Было что снять — True."""
        now = timeutil.now()
        gone = []
        for text, held in self._held.items():
            try:
                old = (now - timeutil.parse_iso(held.at)).total_seconds() > MAX_AGE_S
            except (TypeError, ValueError):
                old = True
            if old:
                gone.append(text)
        for text in gone:
            held = self._held.pop(text)
            log.warning("уведомление в очереди писем шлюза старше %s ч — снято (%s): %s",
                        MAX_AGE_S // 3600, held.kind or "без вида", head(text))
        return bool(gone)

    # ── очередь на диске ─────────────────────────────────────────────────────

    def _load(self) -> None:
        """Очередь из состояния — при создании: синхронно, до первой доставки."""
        try:
            raw = self._s.db.get_state(QUEUE_KEY) or ""
            rows = json.loads(raw) if raw else []
        except Exception as e:                           # noqa: BLE001 — база, мусор в ключе: очередь с нуля
            log.warning("очередь писем шлюза не прочитана: %s — начинаю с пустой", e)
            return
        dropped = 0
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not isinstance(row.get("text"), str) or not row["text"]:
                continue
            text, kind = row["text"][:TEXT_MAX], str(row.get("kind") or "")
            if _monitor(kind):
                dropped += 1
                continue
            if text not in self._held:
                self._held[text] = _Held(kind, str(row.get("at") or ""))
        if dropped:
            log.info("очередь писем шлюза после перезапуска: тревог монитора снято — %s (пока беда длится, "
                     "монитор соберёт их заново)", dropped)
        trimmed = False
        while len(self._held) > KEEP:
            old, gone = self._held.popitem(last=False)
            trimmed = True
            log.warning("очередь писем шлюза полна — вытеснено старое уведомление (%s): %s",
                        gone.kind or "без вида", head(old))
        if self._expire() or trimmed or dropped:
            try:
                self._s.db.set_state(QUEUE_KEY, self._dump())
            except Exception as e:                       # noqa: BLE001
                log.warning("очередь писем шлюза не записана: %s — доставка идёт по памяти", e)
        if self._held:
            log.info("очередь писем шлюза после перезапуска: %s — уйдут на такте монитора", len(self._held))

    def _dump(self) -> str:
        return json.dumps([{"text": text, "kind": held.kind, "at": held.at} for text, held in self._held.items()],
                          ensure_ascii=False)

    async def _save(self) -> None:
        """Очередь — в состояние. Снимок берётся под замком в момент записи: записи
        вперемешку (доставка и такт) кончаются последним видом очереди, а не первым."""
        async with self._save_lock:
            try:
                await asyncio.to_thread(self._s.db.set_state, QUEUE_KEY, self._dump())
            except Exception as e:                       # noqa: BLE001 — доставка не зависит от записи
                log.warning("очередь писем шлюза не записана: %s — доставка идёт по памяти", e)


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
