"""mail.py — слова писем установки: пробное письмо ящика, письмо по событию (запасным каналом, когда
Telegram не подтвердил срочное, и основным — у шлюза без бота), ответ на письмо с кодом выхода из
паузы и письмо с резервной копией.

Один поставщик на три договора слов агента (`notify.mail`, `subscription`, `backups`): сборка роли
называет его тем модулям, кому нужны слова писем. Функции чистые — ни сети, ни базы, ни часов
процесса: момент приходит строкой хранения, пояс показа — именем. Письмо — простой текст без
разметки; тема не длиннее `SUBJECT_MAX`.

Подпись копии в чате и письмо с копией — одни слова: тема и опись шлюзов строятся той же
`render.backup.caption`, что и подпись события копии; тело добавляет к описи, как восстановить.
Типов модуля копий здесь нет (`render` агента не импортирует): копию поставщик читает по форме —
теми полями, что есть у `backups.model.Made`.
"""
from __future__ import annotations

from datetime import datetime
from typing import Final, Protocol, Sequence

from awgbot.common.clock import show_zone
from awgbot.render import backup as copies
from awgbot.render.events import plain
from awgbot.render.moment import STORE_TZ, fmt_dt_ui, iso_dt
from awgbot.render.words import gw_ref

SUBJECT_MAX: Final = 200                 # тема письма — не длиннее (договор слов агента)

PROBE_SUBJECT: Final = "awg-bot: тестовое письмо"
PROBE_BODY: Final = "Почтовый канал бота работает."
ALERT_SUBJECT: Final = "awg-bot: критичный алерт (Telegram недоступен)"
# у шлюза без бота письмо — основной канал, а не запасной: о Telegram тема молчит
ALERT_SUBJECT_NOBOT: Final = "awg-bot: уведомление шлюза"
RESUMED_SUBJECT: Final = "Доступ восстановлен"
RESUMED_BODY: Final = "Код принят, доступ восстановлен."
COPY_BODY: Final = ("Резервная копия сервера AWG во вложении — вместе с шлюзами. Восстановить: пришли файл боту сервера AWG "
                    "или выполни на сервере sudo awg-bot restore <файл>")


class _Gateway(Protocol):
    @property
    def slot(self) -> int: ...
    @property
    def name(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def live(self) -> bool: ...


class _Offline(Protocol):
    @property
    def gateway(self) -> _Gateway: ...
    @property
    def seen(self) -> str: ...
    @property
    def keep_at(self) -> str: ...


class _Why(Protocol):
    @property
    def kind(self) -> str: ...
    @property
    def gateway(self) -> _Gateway | None: ...


class _Caption(Protocol):
    @property
    def gateways(self) -> Sequence[_Gateway]: ...
    @property
    def offline(self) -> Sequence[_Offline]: ...
    @property
    def why(self) -> Sequence[_Why]: ...


class _Made(Protocol):
    @property
    def partial(self) -> bool: ...
    @property
    def made_at(self) -> str: ...
    @property
    def caption(self) -> _Caption: ...


def _slot(g: _Gateway) -> int:
    # снятый шлюз называется без ссылки на карточку — и без номера слота, которого уже нет
    return g.slot if g.live else 0


def _event_stamp(queued_at: str) -> str:
    """Когда было событие — в поясе самой строки хранения: пояса показа у письма по событию нет, а
    метка «(UTC+3)» делает момент однозначным. Пусто или не разобрать — без строки момента."""
    if not queued_at:
        return ""
    try:
        at = datetime.fromisoformat(queued_at)
    except ValueError:
        return ""
    tz = at.tzinfo or STORE_TZ
    return fmt_dt_ui(at if at.tzinfo is not None else at.replace(tzinfo=tz), tz, None, year=True)


class Letters:
    """Поставщик слов писем: исполняет `notify.mail._words.Words`, `subscription._words.Words` и
    `backups._words.Words` одним объектом."""

    def probe_letter(self) -> tuple[str, str]:
        return PROBE_SUBJECT, PROBE_BODY

    def alert_subject(self, nobot: bool) -> str:
        return ALERT_SUBJECT_NOBOT if nobot else ALERT_SUBJECT

    def alert_body(self, text: str, queued_at: str) -> str:
        stamp = _event_stamp(queued_at)
        return text + (f"\n\n{stamp}" if stamp else "")

    def resumed_letter(self) -> tuple[str, str]:
        return RESUMED_SUBJECT, RESUMED_BODY

    def copy_letter(self, made: _Made, zone: str) -> tuple[str, str]:
        # пояс не разобрать — пояс хранения, как у агента: письмо с копией важнее точного часа в нём
        tz = show_zone(zone, STORE_TZ)
        cap = made.caption
        by_slot = {g.slot: gw_ref(g.name, g.label, slot=_slot(g)) for g in cap.gateways}
        refs = [gw_ref(g.name, g.label, slot=_slot(g)) for g in cap.gateways]
        offline = [(by_slot.get(o.gateway.slot) or gw_ref(o.gateway.name, slot=_slot(o.gateway)), o.seen, o.keep_at)
                   for o in cap.offline]
        why = [{"kind": w.kind,
                "ref": gw_ref(w.gateway.name, w.gateway.label, slot=_slot(w.gateway))
                if w.gateway is not None and w.gateway.name else ""}
               for w in cap.why]
        created = iso_dt(made.made_at, tz, None, "?", year=True)
        text = plain(copies.caption(created, refs, offline, copies.event_tail(why), tz=tz, partial=made.partial))
        head, _, rest = text.partition("\n")
        return head[:SUBJECT_MAX], COPY_BODY + (f"\n\n{rest}" if rest else "")


WORDS: Final = Letters()


__all__ = ["Letters", "SUBJECT_MAX", "WORDS"]
