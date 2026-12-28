"""adopt.py — приём события другой установки (шлюза) в очередь сервера: тело `Queue.adopt`.

Источник — слот шлюза (`src` ≥ 1; номер берёт вызывающий из сессии, не из слова). Событие ложится одной строкой
администратору сервера и дальше живёт как своё: доставка, срок, письмо, сводка. Отличия строки источника:

- ключ повтора источника (`src_key`): тот же ключ того же источника второй строки не даёт (ответ `known`), пока
  строка не убрана уборкой; у другого источника тот же ключ — другое событие;
- ключи `thread`, `dedup`, `live` считаются по шаблонам каталога сервера из полей слова и стоят в пространстве
  источника: нить и обновляемое сообщение — приставкой `gw<N>:` (`items.of_source`; они уходят подписчику и
  сравниваются в нескольких местах), «один раз» — по источнику строки (`Outbox.said(…, src)`; наружу не уходит):
  событие шлюза не вытесняет, не гасит и не закрывает события сервера и другого шлюза; такое же событие (имя и
  ключ «один раз»), ещё ждущее администратора от того же источника, — ответ `same`, строки нет и ключ повтора не
  запомнен;
- срочность — каталога сервера, источник вправе только понизить её до «без звука» (`quiet`); из кнопок
  каталога у строки источника остаются только те, что ведут нажатие ему самому (`ROUTED`): прочая действует на установку, чей бот её показал, и под событием шлюза исполнилась бы на сервере
  с полями шлюза;
- момент события `at` — приём минус возраст, который назвал источник; срок жизни — приём плюс названный остаток
  (не назван — без срока); момент приёма — `got` (от него считаются срок письма и уборка);
- письма шлёт только сервер (у шлюза почты нет): по сроку, «сразу» при сетевом отказе канала и «всегда» — после
  коммита приёма, как у своей строки; у строки с изъяном письма «всегда» нет (записи каталога у неё нет);
- действий владельца «после доставки» у строки источника нет (их отвечает очередь): действие, подписанное на
  сервере тем же именем, исполнилось бы по чужому событию;
- потолок источника — `HELD_MAX` строк на его счету: ждущие администратора (не сняты, срок не вышел) и принятые от
  него за последние `HELD_SPAN` в любом состоянии. На потолке новая не ложится (ответ `full`, ключ повтора не
  запомнен): источник держит её у себя и пришлёт позже; повтор уже принятого ключа — `known`, как всегда. Шлюз,
  чей администратор не читает сервер, не растит очередь сервера без конца, а шлюз с чужим кодом не кладёт строки
  быстрее потолка в час: доставленные и короткоживущие строки из счёта не выпадают.

Годность записи (`fit`): запись и вариант есть в каталоге; модуль владельца — из названных вызывающим (модули
роли шлюза с событиями, ядро которых состава ролей не знает), запись не стороны сервера (`side = "server"` — и у
записей общих модулей, которые выпускает только сервер), в полях варианта нет ссылок на
сущности (номера участников, профилей, устройств и слотов у шлюза свои); адресаты варианта включают
администратора; поля по схеме. Не годна — строка с изъяном, как у выпуска не по каталогу: администратору
запасным шаблоном, без полей и нитей, но с источником, ключом повтора и моментами;
настоящую причину называет строка журнала. Строгого режима у приёма нет: это входные данные другого хоста.

Аргументы не по форме (источник вне 1…`SRC_MAX`, ключ повтора пуст или длиннее `SRC_KEY_MAX`, имя или вариант не
по форме каталога) — `ValueError` вызывающему, строки нет: такую строку подписчик не смог бы выдать.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Collection, Final, Mapping

from awgbot.proto import events_load
from awgbot.proto.eventq import Adopted
from awgbot.proto.events_load import SERVER_SIDE, Record, Resolved
from awgbot.proto.events_records import module_of
from awgbot.proto.events_types import RECORDS, REFS, base_of, item_of

from ..clock import Clock
from ..db import Kernel
from .items import (ADMIN, FLAW_FIELDS, FLAW_KIND, FLAW_TO, FLAW_VARIANT, SRC_KEY_MAX, SRC_MAX, To, fold_key,
                    of_source)
from .letters import event_name
from .outbox import Outbox

log = logging.getLogger("awgbot.kernel.events")

AGE_MAX: Final = timedelta(days=366)         # пределы возраста и остатка срока, которые назвал источник
HELD_MAX: Final = 200                        # строк на счету источника — больше не ложится
HELD_SPAN: Final = timedelta(hours=1)        # принятые за это время — на счету источника в любом состоянии
LEFT_MIN: Final = timedelta(seconds=1)


def check_source(src: int) -> None:
    """Источник — слот 1…`SRC_MAX`, иначе `ValueError` (0 — события этой установки, источником не бывает)."""
    if isinstance(src, bool) or not isinstance(src, int) or not 1 <= src <= SRC_MAX:
        raise ValueError(f"источник события — слот 1…{SRC_MAX}")


def check_form(src: int, key: str, kind: str, variant: str) -> None:
    """Аргументы приёма по форме — иначе `ValueError`."""
    check_source(src)
    if not isinstance(key, str) or not 1 <= len(key) <= SRC_KEY_MAX:
        raise ValueError(f"ключ повтора источника — 1…{SRC_KEY_MAX} знаков")
    if not events_load.well_formed(kind, variant):
        raise ValueError("имя события или вариант не по форме каталога")


def _refers(kind: str) -> bool:
    item = item_of(kind)
    base = item if item is not None else base_of(kind)
    if base in REFS:
        return True
    return any(base_of(part) in REFS for part in RECORDS.get(base, {}).values())


# кнопки, которым известно, чьё событие: нажатие бот ведёт тому, кто его сказал (`bot/events/actions.BY`)
ROUTED: Final = frozenset({"do:remarks_mute"})


def fit(records: Mapping[str, Record], kind: str, variant: str, fields: Mapping[str, object],
        owners: Collection[str]) -> tuple[Resolved | None, str, str]:
    """Годна ли запись событию источника: `(решения варианта, "", "")` либо `(None, код изъяна, причина)` — причина
    для строки журнала, без значений полей."""
    record = records.get(kind)
    if record is None:
        return None, FLAW_KIND, "записи нет в каталоге"
    if variant not in record.variants and (variant or record.variants):
        return None, FLAW_VARIANT, "варианта нет в каталоге"
    resolved = record.resolved(variant)
    if module_of(record.owner) not in owners:
        return None, FLAW_KIND, f"запись модуля {record.owner}, он не из модулей источника"
    if record.side == SERVER_SIDE:
        return None, FLAW_KIND, "запись стороны сервера"
    ref = next((name for name, typ in resolved.fields.items() if _refers(typ)), "")
    if ref:
        return None, FLAW_KIND, f"поле {ref} — ссылка на сущность, у источника номера свои"
    if ADMIN not in resolved.audience:
        return None, FLAW_TO, "среди адресатов записи нет администратора"
    problem = events_load.check_fields(resolved, fields)
    if problem:
        return None, FLAW_FIELDS, problem
    return resolved, "", ""


def take(kernel: Kernel, outbox: Outbox, clock: Clock, records: Mapping[str, Record], *, src: int, key: str,
         kind: str, variant: str, fields: Mapping[str, object], age: float, left: float | None, quiet: bool,
         owners: Collection[str]) -> tuple[Adopted, int | None]:
    """Принять событие источника (правила — шапка). Транзакция — как у выпуска: вне транзакции — своя, с замком
    записи с первой строки (проверка ключа, правила, замещение и запись не гоняются с другим потоком); внутри
    транзакции вызывающего — в ней. Ответ — исход и номер легшей строки, по которой уходит письмо «всегда» (нет —
    `None`); повод подписчику и письмо после коммита ставит очередь (`Queue.adopt`)."""
    check_form(src, key, kind, variant)
    data = dict(fields)
    now = clock.now()
    got = str(clock.moment(now))
    # зажим — до перевода в промежуток: число за пределом промежутка (`OverflowError`) не роняет приём
    top = AGE_MAX.total_seconds()
    at = str(clock.moment(now - timedelta(seconds=min(max(age, 0), top))))
    until = "" if left is None else str(clock.moment(now + timedelta(seconds=min(max(left, LEFT_MIN.total_seconds()),
                                                                                    top))))
    with kernel.tx(immediate=True):
        if outbox.known(src, key):
            return "known", None
        if outbox.held(src, got, str(clock.moment(now - HELD_SPAN))) >= HELD_MAX:
            return "full", None
        resolved, flaw, why = fit(records, kind, variant, data, owners)
        if resolved is None:
            log.error("событие %s от шлюза %d не по каталогу сервера (%s) — уйдёт администратору запасным шаблоном",
                      event_name(kind, variant), src, why)
            outbox.put(at=at, kind=kind, variant=variant, urgency="normal", fields="{}", thread="", dedup="",
                       until=until, flaw=flaw, to=(To(ADMIN),), src=src, src_key=key, got=got)
            return "put", None
        thread = fold_key(of_source(src, resolved.thread.key(data, variant))) if resolved.thread is not None else ""
        dedup = resolved.dedup.key(data, variant) if resolved.dedup is not None else ""
        live = fold_key(of_source(src, resolved.live.key(data, variant))) if resolved.live is not None else ""
        if dedup and outbox.said(kind, dedup, To(ADMIN), got, src):
            return "same", None
        if thread and resolved.clears:
            outbox.withdraw(thread)
        elif thread:
            outbox.replace(thread, To(ADMIN))
        urgency = "silent" if quiet and resolved.urgency != "silent" else resolved.urgency
        seqs = outbox.put(at=at, kind=kind, variant=variant, urgency=urgency,
                          fields=json.dumps(data, ensure_ascii=False, sort_keys=True), thread=thread, dedup=dedup,
                          until=until, flaw="", to=(To(ADMIN),), actions=tuple(a for a in resolved.actions if a in ROUTED),
                          live=live, live_end=resolved.live_end, src=src, src_key=key, got=got)
    log.info("событие %s от шлюза %d → admin (поля: %s)", resolved.name, src, ", ".join(sorted(data)) or "нет")
    return "put", (seqs[0] if resolved.mail_always else None)


__all__ = ["AGE_MAX", "HELD_MAX", "HELD_SPAN", "LEFT_MIN", "ROUTED", "check_form", "check_source", "fit", "take"]
