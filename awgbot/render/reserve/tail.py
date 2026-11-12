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


def tail_where(variant: str, reserve: str) -> str:
    """Где осталось значение, которое победило: в аварии и при возврате — на резерве, в С9 — здесь."""
    return "здесь" if variant == "c9" else f"на {_n(reserve)}"


def tail_line(d: dict[str, Any], profile: str, device: str, taken_by: str, reserve: str, variant: str, *,
              tz: tzinfo) -> str:
    """Строка Т-Ж4 по записи спорного (rsvjrn.rebase): profile — имя профиля (ссылкой или
    экранированным текстом), device — экранированное имя устройства (строка про
    устройство), taken_by — «устройство «Pixel» профиля Анна» (кто занял уникальное)."""
    where = tail_where(variant, reserve)
    kind, table, col = str(d.get("kind") or ""), str(d.get("table") or ""), str(d.get("col") or "")
    if device:
        subject = f"устройство «{device}»" + (f" профиля {profile}" if profile and profile != device else "")
    else:
        subject = f"профиль {profile or '?'}"
    if kind == "unique" and table == "claims":
        # код той же цели (приглашение профиля, передача устройства) выпустили обе стороны
        return f"{subject}: код поменяли и там, и здесь — {where} остался свой"
    if kind == "unique":
        made = f"заведённый на {_n(reserve)}" if variant != "c9" else "заведённый здесь"
        return (f"{subject} — его адрес занял {taken_by}, {made}. Выдай «{device}» конфигурацию заново"
                if col == "address" else f"{subject}: изменения не применены — {_TAIL_TAKEN.get(col, 'такое значение уже занято')}")
    if kind == "delete":
        tail = ". Выдай конфигурацию заново" if table == "devices" else ""   # закрытого ключа после отката нет
        return f"{subject}: удаление не перенесено — {where} уже внесено конфликтующее изменение{tail}"
    if kind == "gone":
        return f"{subject}: изменение не перенесено — {where} этой записи уже нет"
    if kind == "failed":
        return f"{subject}: изменение не применено"
    if col in ("private_key", "preshared_key", "public_key"):
        return f"{subject}: ключи поменяли и там, и здесь — {where} остались свои. Выдай конфигурацию заново"
    if d.get("secret"):
        return f"{subject}: код поменяли и там, и здесь — {where} остался свой"
    if col == "block_reason":
        return f"{subject}: блокировка изменена с обеих сторон — {where} осталась своя"
    if (table, col) in _TAIL_ACCOUNT:
        return f"{subject}: Telegram-аккаунт поменяли и там, и здесь — {where} остался свой"
    field = _TAIL_FIELDS.get((table, col))
    if field is None:
        return f"{subject}: изменение внесено с обеих сторон — {where} осталось своё"
    tail, kept = _tail_value(col, d.get("tail"), tz=tz), _tail_value(col, d.get("kept"), tz=tz)
    if col in _TAIL_DATES and field.endswith(" до"):
        return f"{subject}: {field} {tail} — {where} осталось до {kept}"
    return f"{subject}: {field} {tail} — {where} осталось {kept}"


def _tail_head(variant: str, reserve: str, n: int) -> str:
    word = f"{n} {plural_ru(n, 'изменение', 'изменения', 'изменений')}"
    verb = plural_ru(n, "перенесено", "перенесены", "перенесены")
    made = plural_ru(n, "сделанное", "сделанные", "сделанные")
    if variant == "c9":
        return f"⚠️ Не {verb} {word} от гостевого экземпляра на {_n(reserve)}, {made} после потери связи — обнаружены конфликты:"
    return f"⚠️ Не {verb} {word}, {made} здесь перед переездом на {_n(reserve)} — обнаружены конфликты:"


def tail_disputed(variant: str, reserve: str, lines: list[str], total: int, more: str = "") -> str:
    """Т-Ж4: хвост старой эпохи со спорным — пять строк и «и ещё N» (more — готовая
    строка-хвост ссылкой на снимок всего списка; пусто — текстом)."""
    shown = lines[:TAIL_LINES_MAX]
    text = _tail_head(variant, reserve, total) + "".join(f"\n• {line}" for line in shown)
    rest = int(total) - len(shown)
    if rest > 0:
        text += "\n" + (more or f"… и ещё {rest}")
    return text


def tail_snap_rest(reserve: str) -> str:
    """Хвост снимка Т-Ж4 после аварии: строк больше, чем прислал резерв, — остальные в журнале его бота."""
    return f"в журнале гостевого экземпляра на {_n(reserve)}"


def tail_snap_title(variant: str, reserve: str) -> str:
    """Заголовок снимка всего списка Т-Ж4 (экран «весь список»)."""
    if variant == "c9":
        return f"⚠️ Не перенесённые изменения от гостевого экземпляра на {_n(reserve)}"
    return f"⚠️ Не перенесённые изменения, сделанные здесь перед переездом на {_n(reserve)}"


def tail_moved(variant: str, reserve: str, n: int) -> str:
    """Т-Ж5: хвост перенесён целиком (self — свой хвост перенесён здесь после возврата: бот на
    резерве его не принял)."""
    if variant == "c9":
        return f"ℹ️ Изменения от гостевого экземпляра на {_n(reserve)} после потери связи перенесены сюда: {int(n)}"
    if variant == "self":
        return f"ℹ️ Изменения, сделанные здесь перед переездом на {_n(reserve)}, перенесены после возврата: {int(n)}"
    return f"ℹ️ Изменения, сделанные здесь перед переездом на {_n(reserve)}, перенесены туда: {int(n)}"


def follow_stalled(reserve: str, why: str) -> str:
    """Т-Ж6: основа в следовании перестала догонять бот на резерве."""
    return f"⚠️ Данные здесь перестали догонять гостевой экземпляр на {_n(reserve)}: {_e(why)}"


def follow_ok(reserve: str) -> str:
    return f"🟢 Данные здесь снова следуют за гостевым экземпляром на {_n(reserve)}"
