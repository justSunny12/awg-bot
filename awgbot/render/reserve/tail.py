"""tail.py — часть пакета reserve (см. __init__): уведомления журнала данных
резерва — хвост старой эпохи (Т-Ж4…Т-Ж6), строки Т-РУ5б о недошедших правках,
разрыв журнала при открытии, диск резерва. Общие правила — как у пакета: имена
серверов — «имя», без точки в конце, «один раз на расхождение»; пояс показа
(даты в строках хвоста) — аргументом `tz`.

Строки собираются готовыми к разметке: профиль и устройство — уже ссылками или
экранированным текстом (их собирает journal/tail), значения — экранируются здесь."""
from __future__ import annotations

from datetime import date, tzinfo
from typing import Any

from awgbot.render.moment import iso_date_yy
from awgbot.render.units import plural_ru, volume

from .fmt import _e, _n

TAIL_LINES_MAX = 5

# (таблица, колонка) → как назвать правку в строке Т-Ж4 (по схеме); остальные — общей строкой без значений
_TAIL_FIELDS = {
    ("clients", "name"): "имя", ("clients", "device_limit"): "устройств не больше",
    ("clients", "activation_status"): "вход", ("clients", "routing_allowed"): "РФ-доступ",
    ("client_subscription", "period_end"): "срок до", ("client_subscription", "period_start"): "период с",
    ("client_subscription", "status"): "подписка", ("client_quota", "traffic_limit"): "квота",
    ("client_quota", "bonus_bytes"): "бонус", ("devices", "name"): "имя устройства", ("devices", "routing_on"): "РФ-доступ",
    ("device_traffic", "traffic_limit"): "лимит трафика",
}
_TAIL_DATES = ("period_end", "period_start")
# аккаунт Telegram профиля — привязка его участника: занятый аккаунт называет и привязка (`subject`),
# и профиль, которому достался бы чужой участник (`participant_id`)
_TAIL_TAKEN = {"subject": "этот Telegram-аккаунт уже у другого профиля",
               "participant_id": "этот Telegram-аккаунт уже у другого профиля",
               "public_key": "такой ключ уже у другого устройства"}
# спор по аккаунту профиля — без значений: в колонках номера участников, человеку они ничего не говорят
_TAIL_ACCOUNT = {("clients", "participant_id"), ("identities", "participant_id"), ("identities", "subject")}
_TAIL_BYTES = ("traffic_limit", "bonus_bytes")
_TAIL_FLAGS = ("routing_allowed", "routing_on")
_TAIL_WORDS = {"activation_status": {"pending": "не выполнен", "active": "выполнен"},
               "status": {"active": "активна", "expired": "истекла"}}


# ── строки Т-РУ5б и разрыв журнала ───────────────────────────────────────────

def jrn_lost(name: str, first: int, last: int) -> str:
    """Строка Т-РУ5б: возврат не дождался правок бота на резерве (срок вышел) — они не
    применены; сколько их — по номерам."""
    n = last - first + 1
    return (f"⚠️ {n} {plural_ru(n, 'изменение', 'изменения', 'изменений')} от гостевого экземпляра на {_n(name)} не "
            f"{plural_ru(n, 'применено', 'применены', 'применены')} — профили и устройства, изменённые там в последние минуты, "
            "проверь глазами")


def jrn_mine_lost(name: str, first: int, last: int) -> str:
    """Строка Т-РУ5б: гость открылся с разрывом журнала (резерв не дочитал записи) — мои
    решения между его точкой и подтверждённым он не видел, его правки легли поверх."""
    n = last - first + 1
    return (f"⚠️ {n} {plural_ru(n, 'изменение', 'изменения', 'изменений')} перед переездом не "
            f"{plural_ru(n, 'применено', 'применены', 'применены')} на {_n(name)} (журнал на резерве прочитан не целиком) — "
            "правки резерва легли поверх, проверь глазами")


def own_changes_lost(name: str, lost: int) -> str:
    """У резерва событий этого сервера больше, чем в его базе: база откатилась (восстановление из
    резервной копии, потеря диска) — резерв свои записи по этой линии снимает, изменения не вернутся."""
    n = max(1, int(lost))
    return (f"⚠️ {n} {plural_ru(n, 'изменение', 'изменения', 'изменений')} этого сервера не "
            f"{plural_ru(n, 'вернётся', 'вернутся', 'вернутся')}\n"
            f"У {_n(name)} они есть, а здесь их нет — так бывает после восстановления из резервной копии. "
            "Профили и устройства, изменённые незадолго до этого, проверь глазами")


def c9_dropped(name: str) -> str:
    """Итог «🗑 Не ждать» (отметка С9 без рычага снята админом): правки бота на резерве после
    передачи, если были, сюда не придут."""
    return (f"ℹ️ Изменений от {_n(name)} больше не жду — события после переезда утрачены: рекомендуется вручную "
            "проверить профили и устройства, которые могли изменяться в этот период")


def returned_without_guest_tail(name: str) -> str:
    """Строка Т-РУ5б на журнальном пути: гостя на резерве уже не было, всё
    подтверждённое применено в следовании, а последние его записи могли не дойти."""
    return (f"ℹ️ Гостевой экземпляр на {_n(name)} уже остановлен — часть последних изменений за время работы "
            "на резерве могла быть утеряна")


def keep_write_failed(name: str, why: str, no_space: bool = False) -> str:
    """Резерв не может дописать журнал второй стороны (диск): её правки у него не копятся,
    данные для переезда стареют. Совет освободить место — только когда его нет (ENOSPC);
    прочие ошибки ввода-вывода — проверить диск."""
    fix = "освободи место на диске" if no_space else "проверь диск"
    return (f"⚠️ Журнал правок {_n(name)} здесь не пишется: {_e(why)} — данные для переезда не обновляются; "
            f"{fix}, запись возобновится сама")


def open_gap(name: str, gap: int, lost: int) -> str:
    """Админу резерва: база бота основы собрана не по всему её журналу."""
    what = []
    if gap:
        what.append(f"пропущено записей — <b>{gap}</b>")
    if lost:
        what.append(f"не применено изменений — <b>{lost}</b>")
    line = f"Статус синхронизации: {', '.join(what)}.\n" if what else ""    # нулевые счётчики не выводятся; в строке одно двоеточие
    return (f"⚠️ <b>База {_n(name)} развёрнута с частичной потерей журнала событий</b>\n{line}"
            f"Часть последних правок могла не сохраниться. Сервер {_n(name)} получит отчёт о расхождениях при "
            "обратном переезде")


def tail_self_failed(name: str, why: str) -> str:
    """Свой хвост после переезда на резерв не переносится сюда несколько раз подряд
    (сбой базы): правки не потеряны — лежат в хвосте, перенос повторяется."""
    return (f"⚠️ Изменения, сделанные здесь перед переездом на {_n(name)}, пока не перенесены: {_e(why)} — "
            f"повторяю каждую минуту; подробности — <code>journalctl -u awg-bot</code>")


# ── хвост старой эпохи (Т-Ж4…Т-Ж6) ───────────────────────────────────────────

def _date_yy(iso: Any, *, tz: tzinfo) -> str:
    """Дата с годом двумя цифрами: «15.11.26»; ISO-дата без времени — тоже. Чистая
    дата «2026-11-15» — дата как есть, без пересчёта пояса: через parse_iso она
    читалась бы полночью +03 и западнее UTC+3 показала бы предыдущий день."""
    try:
        return date.fromisoformat(str(iso)).strftime("%d.%m.%y")
    except ValueError:
        pass
    shown = iso_date_yy(iso, tz)
    if shown:
        return shown
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%d.%m.%y")
    except ValueError:
        return str(iso)


def _tail_value(col: str, v: Any, *, tz: tzinfo) -> str:
    if v is None or v == "":
        return "&lt;пусто&gt;"
    if col in _TAIL_WORDS and str(v) in _TAIL_WORDS[col]:
        return _TAIL_WORDS[col][str(v)]
    if col in _TAIL_DATES and isinstance(v, str):
        return _e(_date_yy(v, tz=tz))
    if col == "name":
        return f"«{_e(v)}»"
    if col in _TAIL_FLAGS:
        return "вкл" if v else "выкл"
    if col in _TAIL_BYTES:
        if not v:
            return "без ограничения"
        return _e(volume(int(v)))
    return _e(str(v))


def tail_sides(variant: str, reserve: str, own: str = "") -> tuple[str, str]:
    """(где решение держателя, где правка хвоста) — словами строки. Авария (crash): держатель —
    гостевой экземпляр на резерве, хвост — здесь; С9: держатель здесь, хвост — гостевого
    экземпляра на резерве; self — свой хвост перенесён здесь после возврата: правки до переезда
    против решений после него; rearm и open — свой хвост гостевого экземпляра (на резерве) против
    решений основы (`own`): после возврата ему права записи и после его перезапуска."""
    if variant == "c9":
        return "здесь", f"на {_n(reserve)}"
    if variant == "self":
        return "после переезда", "перед переездом"
    if variant in ("rearm", "open"):
        # имя основы неизвестно — словами, без кавычек: в кавычках стоят только имена серверов
        return (f"на {_n(own)}" if own else "на основном сервере"), f"на {_n(reserve)}"
    return f"на {_n(reserve)}", "здесь"


def tail_where(variant: str, reserve: str, own: str = "") -> str:
    """Где осталось значение держателя: в аварии — на резерве, в С9 — здесь."""
    return tail_sides(variant, reserve, own)[0]


def tail_line(d: dict[str, Any], profile: str, device: str, taken_by: str, reserve: str, variant: str, *,
              tz: tzinfo, own: str = "") -> str:
    """Строка сводного уведомления по записи спорного (rsvjrn.rebase): profile — имя профиля
    (ссылкой или экранированным текстом), device — экранированное имя устройства (строка про
    устройство), taken_by — «устройство «Pixel» профиля Анна» (кто занял уникальное). `won`
    записи — чьё значение осталось (нет — держателя): строка называет обе стороны — чьё
    осталось как более позднее и чьё заменено."""
    holder, tail_side = tail_sides(variant, reserve, own)
    kind, table, col = str(d.get("kind") or ""), str(d.get("table") or ""), str(d.get("col") or "")
    won = str(d.get("won") or "holder") == "tail"
    win, lose = (tail_side, holder) if won else (holder, tail_side)
    if device:
        subject = f"устройство «{device}»" + (f" профиля {profile}" if profile and profile != device else "")
    else:
        subject = f"профиль {profile or '?'}"
    if kind == "unique" and table == "claims":
        # код той же цели (приглашение профиля, передача устройства) выпустили обе стороны; в своём
        # хвосте (self) обе стороны — этот сервер до переезда и после него
        if variant == "self":
            return f"{subject}: код поменяли и до переезда, и после него — остался выпущенный после переезда"
        return f"{subject}: код поменяли и там, и здесь — {holder} остался свой"
    if kind == "unique":
        return (f"{subject} — его адрес занял {taken_by}, заведённый {holder}. Выдай «{device}» конфигурацию заново"
                if col == "address" else f"{subject}: изменения не применены — {_TAIL_TAKEN.get(col, 'такое значение уже занято')}")
    if kind == "delete":
        if won:
            return f"{subject}: удалено — удаление {tail_side} позже изменения {holder}"
        again = ". Выдай конфигурацию заново" if table == "devices" else ""   # закрытого ключа после отката нет
        return f"{subject}: удаление {tail_side} заменено более поздним изменением {holder}{again}"
    if kind == "gone":
        return f"{subject}: изменение не перенесено — {holder} этой записи уже нет"
    if kind == "failed":
        return f"{subject}: изменение не применено"
    if col in ("private_key", "preshared_key", "public_key"):
        return f"{subject}: ключи {lose} заменены более поздними {win}. Выдай конфигурацию заново"
    if d.get("secret"):
        return f"{subject}: код {lose} заменён более поздним {win}"
    if col == "block_reason":
        return f"{subject}: блокировка {lose} заменена более поздней {win}"
    if (table, col) in _TAIL_ACCOUNT:
        return f"{subject}: Telegram-аккаунт {lose} заменён более поздним {win}"
    field = _TAIL_FIELDS.get((table, col))
    if field is None:
        return f"{subject}: изменение {lose} заменено более поздним {win}"
    tail, kept = _tail_value(col, d.get("tail"), tz=tz), _tail_value(col, d.get("kept"), tz=tz)
    win_v, lose_v = (tail, kept) if won else (kept, tail)
    return f"{subject}, {field}: {lose_v} {lose} заменено более поздним {win_v} {win}"


def _tail_subject(variant: str, reserve: str) -> str:
    if variant == "c9":
        return f"Изменения от гостевого экземпляра на {_n(reserve)} после потери связи"
    if variant == "rearm":
        return f"Изменения гостевого экземпляра на {_n(reserve)}, сделанные до возврата ему права записи"
    if variant == "open":
        return f"Изменения гостевого экземпляра на {_n(reserve)}, сделанные до его перезапуска"
    return f"Изменения, сделанные здесь перед переездом на {_n(reserve)}"


def tail_replaced(variant: str, reserve: str, moved: int, lines: list[str], total: int, more: str = "", *,
                  replaced: int | None = None) -> str:
    """Сводное уведомление по переносу хвоста со спорным: факт двумя числами (перенесено;
    заменено более поздними решениями — `replaced`, по умолчанию `total`; нули не выводятся),
    пять строк и «и ещё N» по всем `total` записям (more — готовая строка-хвост ссылкой на
    снимок всего списка; пусто — текстом). Правка хвоста, выигравшая спор, — в «перенесено», а
    не в «заменено»; запись иной природы (строки нет, значение занято) — только своей строкой."""
    shown = lines[:TAIL_LINES_MAX]
    gone = int(total) if replaced is None else int(replaced)
    facts = ([f"перенесено — {int(moved)}"] if int(moved) else []) + \
        ([f"заменено более поздними решениями — {gone}"] if gone else [])
    text = f"ℹ️ {_tail_subject(variant, reserve)}" + (f": {', '.join(facts)}" if facts else "")
    text += "".join(f"\n• {line}" for line in shown)
    rest = int(total) - len(shown)
    if rest > 0:
        text += "\n" + (more or f"… и ещё {rest}")
    return text


def tail_snap_rest(reserve: str) -> str:
    """Хвост снимка списка после аварии: строк больше, чем прислал резерв, — остальные в журнале его бота."""
    return f"в журнале гостевого экземпляра на {_n(reserve)}"


def tail_snap_title(variant: str, reserve: str) -> str:
    """Заголовок снимка всего списка заменённого (экран «весь список»)."""
    return f"ℹ️ {_tail_subject(variant, reserve)} — заменено более поздними решениями"


def tail_moved(variant: str, reserve: str, n: int) -> str:
    """Т-Ж5: хвост перенесён целиком, ничего не заменено (self — свой хвост перенесён здесь после
    возврата: бот на резерве его не принял; rearm — свой хвост гостевого экземпляра, которому
    вернули право записи; open — свой хвост гостевого экземпляра после его перезапуска: правки
    прежней эпохи, которую сменила основа)."""
    if variant == "c9":
        return f"ℹ️ Изменения от гостевого экземпляра на {_n(reserve)} после потери связи перенесены сюда: {int(n)}"
    if variant == "self":
        return f"ℹ️ Изменения, сделанные здесь перед переездом на {_n(reserve)}, перенесены после возврата: {int(n)}"
    if variant in ("rearm", "open"):
        return f"ℹ️ {_tail_subject(variant, reserve)}, перенесены: {int(n)}"
    return f"ℹ️ Изменения, сделанные здесь перед переездом на {_n(reserve)}, перенесены туда: {int(n)}"


def follow_stalled(reserve: str, why: str) -> str:
    """Т-Ж6: основа в следовании перестала догонять бот на резерве."""
    return f"⚠️ Данные здесь перестали догонять гостевой экземпляр на {_n(reserve)}: {_e(why)}"


def follow_ok(reserve: str) -> str:
    return f"🟢 Данные здесь снова следуют за гостевым экземпляром на {_n(reserve)}"
