"""backup.py — часть пакета notices (см. __init__): тексты резервной копии
сервера AWG — подпись копии и письмо, уведомление о пропущенной плановой
копии, план восстановления (вопрос в чате и тот же текст в терминале без
HTML), отчёт после восстановления, выход шлюзов на связь.

Имена шлюзов — «имя» (подпись), имя — ссылкой на карточку слота, когда
слот есть на сервере; даты — дд.мм.гг; уведомления без точки в конце."""

from __future__ import annotations

import html
import re

from awgbot.render import backup as _render
from awgbot.render import restore as _restore
from awgbot.render import words as _words
from awgbot.util import timeutil

RESTORE_WAIT_MIN = _render.RESTORE_WAIT_MIN          # сколько ждать выхода шлюза на связь после восстановления


def _e(s) -> str:
    return html.escape(str(s or ""), quote=False)


def gw_ref(name: str, label: str = "", *, slot: int = 0, bot_username: str = "") -> str:
    """«Шлюз 2» (дача): имя — ссылкой на карточку слота, если она есть."""
    return _words.linked(_words.gw_ref(name, label, slot=slot), bot_username)


def chat_ref(bot: dict | None, words: str = "бота шлюза") -> str:
    """«бота шлюза» — ссылкой на чат бота ({'username', 'name'}); бот
    неизвестен — текстом."""
    return _words.linked(_words.chat_ref("gateway_bot", 0, words), chats={"gateway_bot": bot})


def plain(text: str) -> str:
    """Тот же текст для терминала: без тегов, с раскрытыми сущностями."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def _date(iso: str) -> str:
    """Дата на экране: год — только не текущий («15.11», «15.11.25»)."""
    return timeutil.iso_date_ui(iso, "?")


def _date_yy(iso: str) -> str:
    """Дата в подписи копии — с годом всегда: подпись же — тело письма, а письмо лежит годами."""
    return timeutil.iso_date_yy(iso, "?")


def _when(iso: str) -> str:
    return timeutil.iso_dt(iso, "?")


# ── раздел «💾 Бэкапы» ───────────────────────────────────────────────────────

GATEWAYS_IN_BACKUP = "🛰 Конфигурации шлюзов тоже попадают в резервную копию: параметры и ключи линков, настройки ботов"


def no_phrase_line(has_slots: bool) -> str:
    keys = "ключи линков шлюзов" if has_slots else "ключи устройств"
    return f"⚠️ Без ключевой фразы резервную копию не сделать: в ней {keys} — задай фразу в «🔐 Шифрование»"


def slot_backup_line(ref: str, state: str, seen_iso: str = "", keep_at: str = "") -> str:
    """Строка слота в разделе — только когда есть что сказать; state —
    offline | outdated | waiting (gwchannel: gwkeep_line_state)."""
    if state == "offline":
        return f"🟡 {ref} не на связи с {_date(seen_iso)} — в резервной копии его настройки на {_date(keep_at)}"
    if state == "outdated":
        return f"⚠️ {ref}: настройки бота шлюза не сохраняются в резервную копию — обнови агент шлюза"
    if state == "waiting":
        return f"🟡 {ref}: настройки бота шлюза ещё не приходили — придут, когда шлюз выйдет на связь"
    return ""


def missed_backup_notice(has_slots: bool) -> str:
    return _render.missed_text(has_slots)


REKEY_WAIT_TOAST = "Идёт смена ключей линка {name} — резервную копию сниму сразу после неё"
JOIN_WAIT_TOAST = "Идёт подключение шлюза {name} — резервную копию сниму сразу после него"


def backup_refused_notice(reason: str) -> str:
    """Бэкап по расписанию или по событию: Telegram отверг сам файл — повтор
    того же впустую, человеку — что делать."""
    return _render.refused_text(reason)


def rekey_wait_toast(name: str, joining: bool = False) -> str:
    """Всплывашка — до 200 знаков: имя шлюза подрезается. joining — слот в
    сопряжении (подключение командой), а не в смене ключей."""
    tpl = JOIN_WAIT_TOAST if joining else REKEY_WAIT_TOAST
    room = 200 - len(tpl.format(name="«»"))
    short = name if len(name) <= room else name[:max(room - 1, 1)] + "…"
    return tpl.format(name=f"«{short}»")


# ── подпись копии и письмо ───────────────────────────────────────────────────

_EVENT_TAIL = _render._EVENT_TAIL


def event_tail(why: list[dict]) -> str:
    """«после смены ключей линка «Шлюз 2» (дача)»; несколько событий —
    «после изменений шлюзов»."""
    return _render.event_tail(why)


CAPTION_MAX = _render.CAPTION_MAX              # подпись файла в Telegram — не длиннее (видимый текст)


PARTIAL_LINE = _render.PARTIAL_LINE


def backup_caption(created: str, refs: list[str], offline: list[tuple[str, str, str]], why_tail: str = "",
                   *, limit: int = CAPTION_MAX, partial: bool = False) -> str:
    """Подпись копии в чате и тело письма: одна строка на слот — только
    отклонения; без шлюзов — без блока. offline — [(ref, seen, keep_at)].
    Подпись файла в Telegram — не длиннее limit: шлюзы и строки «не на
    связи» — сколько влезает, остальное — «и ещё N». partial — в копии нет
    базы (снимок не снялся): строка-предупреждение сразу под заголовком."""
    return _render.caption(created, refs, offline, why_tail, tz=timeutil.TZ, limit=limit, partial=partial)


MAIL_BODY = ("Резервная копия сервера AWG во вложении — вместе с шлюзами. Восстановить: пришли файл боту сервера AWG "
             "или выполни на сервере sudo awg-bot restore <файл>")


# ── план восстановления (вопрос) ─────────────────────────────────────────────

_PLAN_CASE = {
    "same": "без изменений",
    "rekeyed": "ключи линка новее резервной копии: останутся текущие",
    "device": "в резервной копии другое устройство: связь останется текущей",
    "twin": "устройство в переезде: останется текущим",
    "removed": "снят после создания резервной копии: она применяется только к текущим шлюзам",
    "added": "добавлен после создания резервной копии: останется как есть",
}


def _plan_ref(s, bot_username: str) -> str:
    live = s.case not in ("removed", "restored")
    return gw_ref(s.name, s.label, slot=s.slot if live else 0, bot_username=bot_username)


def restore_plan(plan, *, bot_username: str = "") -> str:
    """Вопрос перед восстановлением: что вернётся, что останется текущим,
    что будет со шлюзами."""
    parts = [f"♻️ Восстановить резервную копию от {_when(plan.created_at)}?"]
    from awgbot.domain.fleet import restore as fleet_restore
    version = fleet_restore.version_lines(getattr(plan, "release", None) or {})
    if plan.line == "same":
        parts[0] += ("\nВернутся к тому моменту настройки профилей, устройств и сервера; профили и "
                     "устройства, созданные или удалённые после создания резервной копии, останутся как сейчас.\n"
                     "Статистика расхода трафика сохранится.")
        parts.append("Не откатятся: сроки и блокировки — истёкшее и заблокированное останется таким; "
                     "бонусы и отметки сброса трафика")
    elif plan.line == "clean":
        parts.append("🆕 Сервер AWG новый: всё — из резервной копии, включая ключ сервера, порт и подсеть пользователей, — "
                     "устройства и шлюзы подключатся со своими прежними конфигами")
    elif plan.line == "unreadable":
        kept = [_plan_ref(s, "") for s in plan.slots if s.case not in ("removed", "restored")]
        text = "⚠️ Текущая база не читается — сопоставлять не с чем: всё возьму из резервной копии"
        if kept:
            text += f". Шлюзы — по файлам линков на сервере: {', '.join(kept)} останутся на текущих ключах"
            first = plan.slot(1)
            if plan.first_slot_back and first is not None:
                text += (f"; {_plan_ref(first, '')} мог быть снят после создания резервной копии — тогда он вернётся, "
                         "сними его снова")
        parts.append(text)
    else:
        clients, devices = plan.replaced
        what = " и ".join(x for x in (f"профили ({clients})" if clients else "",
                                       f"устройства ({devices})" if devices else "") if x)
        parts.append(f"⚠️ Резервная копия снята на другом сервере: текущие {what} будут удалены и потеряют доступ, их место "
                     "займут профили и устройства из резервной копии. Шлюзы этого сервера останутся как есть")
    if plan.line != "same" and plan.expired_now:
        parts.append(f"Подписки, истёкшие после создания резервной копии ({plan.expired_now}), сразу станут истёкшими — "
                     "доступа у них не будет ни минуты")
    if plan.empty and plan.copy_slots():
        refs = ", ".join(_plan_ref(s, bot_username) for s in plan.slots if s.case == "restored")
        host = plan.host_copy or plan.host_cur
        parts.append(f"🛰 Шлюзы из резервной копии вернутся: {refs}. Они найдут сервер по адресу <code>{_e(host)}</code> — "
                     "если сервер AWG переехал, этот адрес должен вести сюда. Линки поднимутся, если ключи на "
                     "шлюзах те же, что в резервной копии: после восстановления проверю каждый")
    elif plan.line != "unreadable" and plan.slots:
        lines = ["🛰 Шлюзы — связь с сервером AWG останется текущей:"]
        lines += [f"• {_plan_ref(s, bot_username)} — {_PLAN_CASE.get(s.case, '')}" for s in plan.slots]
        lines.append("Настройки ботов шлюзов из резервной копии предложу в их чатах при расхождении с текущими")
        parts.append("\n".join(lines))
    if plan.host_copy and plan.host_cur and plan.host_copy != plan.host_cur:
        parts.append(f"⚠️ В резервной копии адрес сервера <code>{_e(plan.host_copy)}</code>, сейчас — "
                     f"<code>{_e(plan.host_cur)}</code>. Устройства и шлюзы ищут сервер по прежнему: пока он "
                     "не ведёт сюда, они не подключатся. Шлюзам новый адрес придёт сам, как только они выйдут "
                     "на связь; устройствам — только с перевыпущенным конфигом")
    if version:
        # строка версии — первой после заголовка (у той же линии заголовок несёт и абзац о том, что вернётся)
        head, _, tail = parts[0].partition("\n")
        parts[0] = head + "\n" + "\n".join(version) + ("\n" + tail if tail else "")
    return "\n\n".join(parts)


# ── отчёт после восстановления ───────────────────────────────────────────────

_DONE_CASE = _restore.DONE_CASE
WAITING = _restore.WAITING


LOST_SHOWN = _restore.LOST_SHOWN
LOST_TITLE = _restore.LOST_TITLE


def restore_lost_rows(lost: list, bot_username: str = "") -> list[str]:
    """Строки устройств, которые не встали, — и отчёта, и снимка всего списка."""
    return [_restore.lost_row(d.get("device"), _client_ref(d, bot_username), d.get("address")) for d in lost]


def restore_report(created_at: str, report: dict, *, bot_username: str = "", snap: str = "") -> str:
    """Отчёт админу после восстановления: итог по каждому шлюзу и
    устройства, которые не встали (пять и «и ещё N» — ссылкой на снимок snap)."""
    slots = []
    for s in report.get("slots") or []:
        case = str(s.get("case") or "")
        live = case != "removed"
        ref = gw_ref(s.get("name", ""), s.get("label", ""), slot=int(s.get("slot") or 0) if live else 0,
                     bot_username=bot_username)
        slots.append((case, ref, gw_ref(s.get("name", ""))))
    lost = report.get("lost") or []
    rest = len(lost) - LOST_SHOWN
    more = ""
    if rest > 0 and snap:
        from awgbot.util.textfmt import more_line
        more = more_line(rest, bot_username, snap)
    return _restore.report(_when(created_at), slots, restore_lost_rows(lost[:LOST_SHOWN], bot_username), len(lost),
                           more)


def _client_ref(d: dict, bot_username: str) -> str:
    """Имя профиля — ссылкой на его карточку (id в отчёте слияния); профиль
    админа и отчёт без id — текстом."""
    import types
    from awgbot.util.textfmt import profile_link
    if not d.get("client_id") or not bot_username:
        return _e(d.get("client"))
    return profile_link(types.SimpleNamespace(id=int(d["client_id"]), tg_id=int(d.get("client_tg") or 0),
                                              name=str(d.get("client") or "")), bot_username)


def gateway_back(ref: str) -> str:
    return _render.gateway_back(ref)


def gateway_not_back(ref: str, *, empty: bool, link_if: str = "", bot: dict | None = None,
                     no_bot: bool = False) -> str:
    return _render.gateway_not_back(ref, empty=empty, chat=chat_ref(bot), no_bot=no_bot)
