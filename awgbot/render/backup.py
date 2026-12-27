"""backup.py — тексты событий резервных копий: подпись копии (она же тело
письма), пропущенная и не отправленная копия, выход
шлюзов на связь после восстановления, настройки шлюза из копии на сервере
(сторона шлюза).

Слова те же, что у прежних функций текста (`domain/notices/backup`,
`domain/notices/gateway`): там они теперь берутся отсюда. Имена шлюзов —
«имя» (подпись), имя — меткой ссылки на карточку слота; даты в подписи копии —
с годом всегда (подпись же — тело письма, а письмо лежит годами).
"""
from __future__ import annotations

from datetime import tzinfo
from typing import Any, Final, Sequence

from awgbot.proto import events as ev
from awgbot.render import moment as _moment
from awgbot.render.moment import fmt_dt_ui, iso_dt
from awgbot.render.events import Shown, plain, template
from awgbot.render.gateways import terms as gw_terms
from awgbot.render.textfmt.atoms import _u16
from awgbot.render.units import plural_ru
from awgbot.render.words import entity, esc_blank as esc, gw_ref, items, lines, now, nth, os_line, text

_e = esc

RESTORE_WAIT_MIN: Final = 15          # сколько ждать выхода шлюза на связь после восстановления
CAPTION_MAX: Final = 1024             # подпись файла в Telegram — не длиннее (видимый текст, единицы UTF-16)


def missed_text(has_gateways: bool) -> str:
    keys = "ключи линков шлюзов" if has_gateways else "ключи устройств"
    return (f"⚠️ Плановая резервная копия сервера AWG не сделана: ключевая фраза шифрования не задана, а в резервной копии "
            f"{keys}. Задай ключевую фразу в «💾 Бэкапы» → «🔐 Шифрование»")


def refused_text(os: str = "") -> str:
    """Копия по расписанию или по событию не снята: файл, который обязан в ней быть, не прочитан — неполная копия
    выглядела бы целой. `os` — строка текста системы (разметка): какой файл и почему."""
    return ("⚠️ Резервная копия сервера AWG не снята: файл, который в неё входит, не прочитан — почини его и сделай копию "
            "вручную в «⚙️ Настройки → 💾 Бэкапы»" + (f"\n{os}" if os else ""))


# ── подпись копии и письмо ───────────────────────────────────────────────────

_EVENT_TAIL: Final = {
    "rekey": "после смены ключей линка {ref}",
    "assign": "после назначения шлюза {ref}",
    "replace": "после замены устройства {ref}",
    "remove": "после снятия шлюза {ref}",
    "chport": "после смены порта канала конфигурации",
    "host": "после смены адреса сервера",
    "keep": "после настройки нового устройства {ref}",
}


def event_tail(why: Sequence[Any]) -> str:
    """«после смены ключей линка «Шлюз 2» (дача)»; несколько событий —
    «после изменений шлюзов»."""
    kinds = {(w.get("kind"), w.get("ref", "")) for w in why if isinstance(w, dict)}
    if not kinds:
        return ""
    if len(kinds) > 1:
        return "после изменений шлюзов"
    kind, ref = next(iter(kinds))
    words = _EVENT_TAIL.get(kind, "") if isinstance(kind, str) else ""
    return (words or "после изменений шлюзов").format(ref=ref)


PARTIAL_LINE: Final = ("⚠️ <b>Резервная копия неполная:</b> база данных бота не выгружена, причина — в журнале бота. На "
                       "сервере сохранён предыдущий полный архив")


def caption(created: str, refs: list[str], offline: Sequence[tuple[str, str, str]], why_tail: str = "",
            *, tz: tzinfo, limit: int = CAPTION_MAX, partial: bool = False) -> str:
    """Подпись копии в чате и тело письма: одна строка на слот — только
    отклонения; без шлюзов — без блока. offline — [(ref, seen, keep_at)].
    Подпись файла в Telegram — не длиннее limit: шлюзы и строки «не на
    связи» — сколько влезает, остальное — «и ещё N». partial — в копии нет
    базы (снимок не снялся): строка-предупреждение сразу под заголовком."""
    head = f"💾 Резервная копия сервера AWG от {created}" + (f" — {why_tail}" if why_tail else "")
    if partial:
        head += "\n" + PARTIAL_LINE

    def size(refs_line: str, off: list[str]) -> int:
        return _u16(plain("\n".join([head] + ([refs_line] if refs_line else []) + off)))

    # сначала — кто не на связи (по ним человеку решать), перечень шлюзов — в оставшееся место
    least = _refs_line(refs, 0) if refs else ""
    off: list[str] = []
    for i, (ref, seen, keep_at) in enumerate(offline):
        line = (f"🟡 {ref} не на связи с {_moment.iso_date_yy(seen, tz, '?')} — его настройки в резервной копии на "
                f"{_moment.iso_date_yy(keep_at, tz, '?')}")
        rest = len(offline) - i - 1
        if size(least, off + [line] + ([_offline_more(rest)] if rest else [])) <= limit:
            off.append(line)
            continue
        off.append(_offline_more(len(offline) - i))
        break
    refs_line = ""
    if refs:
        k = len(refs)
        while k > 0 and size(_refs_line(refs, k), off) > limit:
            k -= 1
        refs_line = _refs_line(refs, k)
    return "\n".join([head] + ([refs_line] if refs_line else []) + off)


def _refs_line(refs: list[str], k: int) -> str:
    shown = ", ".join(refs[:k])
    rest = len(refs) - k
    if not k:
        return f"🛰 Шлюзов: {len(refs)}"
    return "🛰 Шлюзы: " + shown + (f" и ещё {rest}" if rest else "")


def _offline_more(n: int) -> str:
    return f"🟡 И ещё {n} {plural_ru(n, 'шлюз', 'шлюза', 'шлюзов')} не на связи — их настройки в резервной копии на дату последней связи"


def copy_caption(at: str, gateways: Sequence[tuple[int, str, str]], offline: Sequence[tuple[int, str, str, str]],
                 why: Sequence[tuple[Any, int, str, str]], *, tz: tzinfo, partial: bool) -> str:
    """Подпись копии по её описи — у события копии и у копии по кнопке: `at` — момент снятия; шлюзы — (слот, имя,
    подпись); кто из них не на связи — (слот, имя, когда был на связи, на какую дату его настройки); события копии —
    (вид, слот, имя, подпись), без шлюза имя пусто."""
    refs, by_id = [], {}
    for slot, name, label in gateways:
        by_id[slot] = gw_ref(name, label, slot=slot)
        refs.append(by_id[slot])
    off = [(by_id.get(slot) or gw_ref(name, slot=slot), seen, keep) for slot, name, seen, keep in offline]
    tail = event_tail([{"kind": kind, "ref": gw_ref(name, label, slot=slot) if name else ""}
                       for kind, slot, name, label in why])
    created = fmt_dt_ui(_moment.parse_iso(at, tz), tz, None, year=True)
    return caption(created, refs, off, tail, tz=tz, partial=partial)


def _caption(s: Shown, partial: bool) -> str:
    """Подпись из полей события: перечни шлюзов, не на связи и событий — параллельными полями. Слоты и подписи
    событий идут по номеру события, как их называли поля прежде."""
    labels = items(s, "labels")
    gateways = [(*entity(g), str(nth(labels, i))) for i, g in enumerate(items(s, "gateways"))]
    seen, keep = items(s, "offline_seen"), items(s, "offline_keep")
    offline = [(*entity(g), str(nth(seen, i)), str(nth(keep, i))) for i, g in enumerate(items(s, "offline"))]
    why_slots, why_labels = items(s, "why_slots"), items(s, "why_labels")
    why = [(kind, *entity(nth(why_slots, i, None)), str(nth(why_labels, i))) for i, kind in enumerate(items(s, "why"))]
    return copy_caption(text(s, "at"), gateways, offline, why, tz=s.tz, partial=partial)


# ── после восстановления: шлюзы выходят на связь ─────────────────────────────

def gateway_back(ref: str) -> str:
    return f"🟢 {ref} на связи после восстановления"


def gateway_not_back(ref: str, *, empty: bool) -> str:
    """Шлюз не вышел на связь за срок."""
    if empty:
        # пустой сервер после восстановления: путь — «🔁 Заменить» → «🔁 Это же заново»
        return (f"⚠️ {ref} не вышел на связь за {RESTORE_WAIT_MIN} минут после восстановления. Если на шлюзе "
                f"ключи линка новее резервной копии — подключи его заново: карточка шлюза → «{gw_terms.SETUP}» → "
                f"«{gw_terms.REPLACE}»")
    return (f"⚠️ {ref} не вышел на связь за {RESTORE_WAIT_MIN} минут после восстановления — связь с ним не "
            "менялась, проверь шлюз: <code>sudo awg-bot status</code>")


def _wait_ref(s: Shown) -> str:
    """Шлюз слота; слот снят с сервера после копии — без ссылки на карточку."""
    slot, name = entity(s.get("slot"))
    return gw_ref(name, text(s, "label"), slot=0 if s.get("removed") else slot)


# ── сторона шлюза: настройки из копии на сервере AWG ─────────────────────────

# группы настроек из копии (`KeepGroup` канала шлюза) словами; код без слов не показывается — человеку он ничего не
# говорит, и тогда называется всё целиком
KEEP_GROUPS: Final = {"ssh_tunnel": "SSH-доступ из туннеля", "ssh_filter": "фильтр SSH-доступа снаружи",
                      "ssh_allow": "адреса SSH-доступа снаружи"}
KEEP_ALL: Final = "настройки шлюза"
# почему настройки из копии не встали (`gw.keep.model.NotReturned`); код без слов — общей фразой, не кодом
KEEP_WHY: Final = {"ssh": "правила SSH-доступа не записались"}
KEEP_WHY_UNKNOWN: Final = "причина не названа"


def keep_received(groups: Sequence[str], at_iso: str, *, tz: tzinfo, ref_at: Any = None) -> str:
    """Переустановка того же устройства: настройки шлюза из копии на сервере
    AWG применены молча — что именно и на какую дату (без метки пояса, год —
    только не текущий; даты нет — без неё)."""
    when = iso_dt(at_iso, tz, ref_at, "", label=False)
    named = [KEEP_GROUPS[g] for g in groups if g in KEEP_GROUPS]
    what = ", ".join(named) if named else KEEP_ALL
    return f"💾 Настройки шлюза получены с сервера AWG: {what}" + (f" — как на {when}" if when else "")


def keep_failed(why: str, os: str = "") -> str:
    """Переустановка того же устройства: настройки с сервера AWG не встали —
    ничего не изменилось, копия на сервере цела, повтор при следующем подключении;
    `os` — строка текста системы (разметка)."""
    said = KEEP_WHY.get(why, KEEP_WHY_UNKNOWN)
    return lines(f"⚠️ Настройки шлюза с сервера AWG не применены: {said} — остались текущие, копия на "
                 "сервере цела; повторю при следующем подключении к серверу", os)


# ── шаблоны ──────────────────────────────────────────────────────────────────

@template(ev.evt_backup_missed)
def _missed(s: Shown) -> str:
    return missed_text(bool(s.fields["has_gateways"]))


@template(ev.evt_backup_refused)
def _refused(s: Shown) -> str:
    return refused_text(os_line(s))


@template(ev.evt_backup_done)
def _done(s: Shown) -> str:
    return _caption(s, False)


@template(ev.evt_backup_partial)
def _partial(s: Shown) -> str:
    return _caption(s, True)


@template(ev.evt_backup_gateway_back)
def _back(s: Shown) -> str:
    return gateway_back(_wait_ref(s))


@template(ev.evt_backup_gateway_not_back, variants=["empty_server"])
def _not_back_empty(s: Shown) -> str:
    return gateway_not_back(_wait_ref(s), empty=True)


@template(ev.evt_backup_gateway_not_back, variants=["same_link"])
def _not_back_same(s: Shown) -> str:
    return gateway_not_back(_wait_ref(s), empty=False)


@template(ev.evt_backup_gateway_settings_returned)
def _keep_received(s: Shown) -> str:
    return keep_received([str(g) for g in items(s, "groups")], text(s, "at"), tz=s.tz, ref_at=now(s.tz))


@template(ev.evt_backup_gateway_settings_not_returned)
def _keep_failed(s: Shown) -> str:
    return keep_failed(text(s, "reason"), os_line(s))
