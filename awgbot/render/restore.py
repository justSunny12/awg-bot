"""restore.py — тексты восстановления из резервной копии: план в вопросе перед восстановлением
и причины отказа осмотра (общие у бота и терминала `awg-bot restore`), события после
восстановления — отчёт (итог по шлюзам и устройства, которые не встали) и отказ.

Слова те же, что у прежних функций текста (`domain/notices/backup`,
`bot/texts/settings/backup`) и причин отказа сценария восстановления: там они
теперь берутся отсюда. Восстановление выпуск не меняет — строки версии нет. Шлюз — «имя» (подпись), имя — меткой ссылки на карточку слота, снятый
— без ссылки; профиль — меткой ссылки на его карточку.
"""
from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Any, Callable, Final, Mapping, Sequence

from awgbot.proto import events as ev
from awgbot.proto import release
from awgbot.render.events import Shown, ref, template
from awgbot.render.moment import iso_dt
from awgbot.render.words import OCCUPIED, entity, esc_blank as esc, esc_q, gw_ref, items, now, nth, os_line, text

LOST_SHOWN: Final = 5
COPY_IN_MB: Final = 20                      # `backups.model.COPY_IN_MAX` в мегабайтах (показ части агента не берёт)
LOST_TITLE: Final = "⚠️ Не восстановлено из резервной копии"
# метка хвоста «и ещё N» отчёта: адрес снимка всего списка подставит интерфейс, нет адреса — остаётся текст
MORE: Final = "lost_rows"
WAITING: Final = "🟡 жду выхода на связь"

DONE_CASE: Final = {
    "rekeyed": "ключи линка оставлены текущие",
    "device": "в резервной копии было другое устройство — связь оставлена текущей",
    "twin": "устройство в переезде — оставлено текущим",
    "added": "добавлен после создания резервной копии — оставлен как есть",
    "restored": "восстановлен из резервной копии",
}


# ── план в вопросе ───────────────────────────────────────────────────────────

PLAN_CASE: Final = {
    "same": "без изменений",
    "unread": "ключи линка не прочитаны — останутся текущие",
    "rekeyed": "ключи линка сменились после создания резервной копии — останутся текущие",
    "device": "в резервной копии другое устройство — связь останется текущей",
    "twin": "устройство в переезде — останется текущим",
    "removed": "снят после создания резервной копии — она к нему не применится",
    "restored": "встанет из резервной копии",
    "added": "добавлен после создания резервной копии — останется как есть",
}


def _plain(value: str) -> str:
    return value


def plan_lines(plan: Any, when: str, *, quote: Callable[[str], str] = _plain,
               gateway: Callable[[Any, str], str] | None = None) -> list[str]:
    """План восстановления (`backups.RestorePlan`) абзацами вопроса: `when` — момент копии готовыми
    словами, `quote` — как показать имя и адрес (бот экранирует разметку, терминал вычищает
    управляющие знаки), `gateway` — как назвать шлюз плана по его слоту и имени без кавычек (бот — дверью на
    карточку; пусто — именем через `quote`). Что вернётся, что останется текущим, что будет со шлюзами; нули не
    выводятся."""
    def name(s: Any) -> str:
        shown = str(s.name or s.label or s.slot)
        return f"«{gateway(s, shown) if gateway is not None else quote(shown)}»"

    version = f" (v{quote(str(plan.version))})" if plan.version else ""
    head = f"♻️ Восстановить резервную копию от {when}{version}?"
    out: list[str] = []
    if plan.line == "same":
        head += ("\nВернутся к тому моменту настройки профилей, устройств и сервера; профили и устройства, "
                 "созданные или удалённые после создания резервной копии, останутся как сейчас.\n"
                 "Статистика расхода трафика сохранится.")
        out.append("Не откатятся: сроки и блокировки — истёкшее и заблокированное останется таким; "
                   "бонусы и отметки сброса трафика")
    elif plan.line == "clean":
        out.append("🆕 Сервер AWG новый: всё — из резервной копии, включая ключ сервера, порт и подсеть "
                   "пользователей, — устройства и шлюзы подключатся со своими прежними конфигами")
    elif plan.line == "unreadable":
        kept = [name(s) for s in plan.slots if s.case not in ("removed", "restored")]
        line = "⚠️ Текущая база не читается — сопоставлять не с чем: всё возьму из резервной копии"
        if kept:
            line += f". Шлюзы — по файлам линков на сервере: {', '.join(kept)} останутся на текущих ключах"
            first = next((s for s in plan.slots if int(s.slot) == 1), None)
            if plan.first_slot_back and first is not None:
                line += (f"; {name(first)} мог быть снят после создания резервной копии — тогда он вернётся, "
                         "сними его снова")
        out.append(line)
    else:
        what = " и ".join(x for x in (f"профили ({plan.replaced_profiles})" if plan.replaced_profiles else "",
                                       f"устройства ({plan.replaced_devices})" if plan.replaced_devices else "")
                           if x)
        lost = f": текущие {what} будут удалены и потеряют доступ, их место займут профили и устройства из " \
               "резервной копии" if what else ""
        out.append(f"⚠️ Резервная копия снята на другом сервере{lost}. Шлюзы этого сервера останутся как есть")
    if plan.line != "same" and plan.expired_now:
        out.append(f"Подписки, истёкшие после создания резервной копии ({plan.expired_now}), сразу станут "
                   "истёкшими — доступа у них не будет ни минуты")
    back = [name(s) for s in plan.slots if s.case == "restored"]
    if plan.empty and back:
        host = quote(str(plan.host_copy or plan.host_cur))
        out.append(f"🛰 Шлюзы из резервной копии вернутся: {', '.join(back)}. Они найдут сервер по адресу {host} — "
                   "если сервер AWG переехал, этот адрес должен вести сюда. Линки поднимутся, если ключи на "
                   "шлюзах те же, что в резервной копии: после восстановления проверю каждый")
    elif plan.line != "unreadable" and plan.slots:
        rows = [f"• {name(s)} — {PLAN_CASE.get(str(s.case), str(s.case))}" for s in plan.slots]
        out.append("\n".join(["🛰 Шлюзы — связь с сервером AWG останется текущей:", *rows]))
    if plan.host_copy and plan.host_cur and plan.host_copy != plan.host_cur:
        out.append(f"⚠️ В резервной копии адрес сервера {quote(str(plan.host_copy))}, сейчас — "
                   f"{quote(str(plan.host_cur))}. Устройства и шлюзы ищут сервер по прежнему: пока он не ведёт "
                   "сюда, они не подключатся. Шлюзам новый адрес придёт сам, как только они выйдут на связь; "
                   "устройствам — только с перевыпущенным конфигом")
    return [head, *out]


# причина отказа осмотра и запуска (`backups.model`) → слова; у причин, чей выход из чата и с терминала
# разный, — по входу (`terminal`). Каждая фраза самостоятельна: терминал показывает её без приставки
INSPECT_WHY: Final = {
    "open": "резервная копия не зашифрована — восстанавливаются только шифрованные резервные копии (.tgz.enc)",
    "not_backup": "не похоже на резервную копию сервера AWG",
    "copy_generation": "резервная копия снята на другом поколении AmneziaWG — восстановление из неё невозможно",
    "build_copy": "резервная копия снята промежуточной сборкой — её база этой версии не подходит",
    "schema_newer": "база резервной копии новее установленной версии — сначала обнови сервер AWG",
    "db_unreadable": "база в резервной копии не читается — восстанавливать нечего",
    "too_big": f"файл больше {COPY_IN_MB} МБ — резервная копия такой не бывает",
    "prepared": "это файл, приготовленный к восстановлению, а не резервная копия — пришли сам файл резервной "
                "копии (.tgz.enc)",
    "running": "восстановление уже запущено",
    "busy": OCCUPIED,
}
_BY_INPUT: Final = {          # (из чата, с терминала)
    "no_phrase": ("резервная копия зашифрована, а ключевая фраза здесь не задана — задай её в «💾 Бэкапы» "
                  "и пришли файл снова",
                  "ключевая фраза резервных копий на этом сервере не задана — введи фразу, которой зашифрована "
                  "резервная копия"),
    "wrong_phrase": ("не удалось расшифровать — ключевая фраза не подходит: резервную копию, снятую с прежней "
                     "фразой, восстанови в терминале сервера: sudo awg-bot restore <файл>",
                     "не удалось расшифровать — ключевая фраза не подходит или файл повреждён"),
    "other_admin": ("резервная копия другого администратора — из чата её не восстановить; на сервере: "
                    "sudo awg-bot restore <файл>",
                    "резервная копия другого администратора"),
    "no_file": ("резервная копия больше не отложена (срок вышел) — пришли файл снова",
                "резервная копия больше не отложена (срок вышел) — запусти восстановление заново"),
    # из чата больше предела бот файл не скачивает: выход — терминал
    "too_big": (f"резервная копия больше {COPY_IN_MB} МБ — из чата бот её не скачает; восстанови в терминале "
                "сервера: sudo awg-bot restore <файл>", INSPECT_WHY["too_big"]),
}
# юнит сценария ставится с `--collect` и после выхода из перечня юнитов уходит, а журнал его остаётся
UNKNOWN_LAUNCH: Final = "исход запуска неизвестен — проверь: journalctl -u 'awg-bot-restore-*' -o cat"
# в чате журнала юнита не прочесть: исход скажет перезапуск бота с отчётом, а его нет — повтор присланным заново
UNKNOWN_LAUNCH_CHAT: Final = ("служба хоста не ответила на запуск — восстановление могло начаться: если бот не "
                              "перезапустится и не пришлёт отчёт за несколько минут, пришли файл снова")
# причина отказа службы хоста при запуске (`data.host.why`) → слова
_LAUNCH_WHY: Final = {
    "copy": "файл восстановления не принят",
    "store": "копия не легла во временный каталог — места на диске нет или файл больше предела",
    "spawn": "юнит сценария не запустился",
}


def inspect_why(why: str, data: Mapping[str, Any] | None = None, *, terminal: bool = False,
                quote: Callable[[str], str] = _plain) -> str:
    """Причина отказа осмотра и запуска словами; код вне перечня — пусто (показ решает сам). Данные отказа
    (версии, причина службы хоста) — через `quote`, как имена в плане: они пришли из копии и с провода."""
    d = data or {}
    version, installed = quote(str(d.get("version") or "")), quote(str(d.get("installed") or ""))
    if why == "too_old":
        if version:
            return f"резервная копия снята версией {version} — резервные копии версий до {release.LINE} не применяются"
        return f"резервная копия снята версией до {release.LINE} — восстановиться из неё не получится"
    if why == "newer":
        here = f", а здесь установлена {installed}" if installed else ""
        return (f"резервная копия снята версией {version or 'новее установленной'}{here} — сначала обнови "
                "сервер AWG, затем восстанови резервную копию")
    if why == "launch":
        raw = d.get("host")
        host: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
        if host.get("code") in ("timeout", "unavailable"):
            return UNKNOWN_LAUNCH if terminal else UNKNOWN_LAUNCH_CHAT
        cause = _LAUNCH_WHY.get(str(host.get("why") or ""), quote(str(host.get("why") or host.get("code") or WHY_UNNAMED)))
        # отказ запуска убирает и отложенную копию: из чата повтор — только присланным заново
        again = "" if terminal else ", пришли файл снова"
        return f"служба хоста не запустила восстановление: {cause} — ничего не изменилось{again}"
    if why in _BY_INPUT:
        return _BY_INPUT[why][1 if terminal else 0]
    return INSPECT_WHY.get(why, "")


# ── отказ ────────────────────────────────────────────────────────────────────

# причина отказа (`backups.model.RestoreCode`) → слова; до остановки службы ничего не изменилось, после —
# изменения отменены и служба поднята
RESTORE_WHY: Final = {
    "busy": OCCUPIED,
    "open": "резервная копия не зашифрована — восстанавливаются только шифрованные резервные копии (.tgz.enc)",
    "decrypt": "не расшифровалась — ключевая фраза некорректна или файл повреждён",
    "unpack": "не удалось распаковать резервную копию",
    "not_backup": "указанный файл не похож на резервную копию",
    "label": "метка резервной копии не прошла проверку",
    "newer": ("резервная копия снята на более новой версии — сначала обнови сервер AWG кнопкой «⬆️ Обновить», "
              "затем восстанови резервную копию"),
    "plan": "план восстановления не построен — ничего не изменилось",
    "old_os": "системе сервера нужен systemd 253 или новее (Debian 13, Ubuntu 24.04) — ничего не изменилось",
    "awg_dir": "каталог конфигов AWG в настройках службы хоста не по форме — ничего не изменилось",
    "stop": "служба не остановилась — ничего не изменилось",
    "copy_lost": "распакованная резервная копия потерялась по дороге",
    "merge": "слияние не прошло — изменения отменены, сервис поднят",
    "prepare": "подготовка не прошла — изменения не применены, сервис поднят",
    "blocks": "DROP заблокированным не наложен — ничего не изменилось, сервис поднят",
    "swap": "замена не прошла — вернул прежнее, сервис поднят",
    "aborted": "операция прервана",
}
WHY_UNNAMED: Final = "причина не названа"
# слияние сверило план заново, а он разошёлся с тем, что человек видел в вопросе (`merge` + «plan changed»)
PLAN_CHANGED: Final = "с момента вопроса изменились шлюзы или база — запусти восстановление заново"
_PLAN_CHANGED_DETAIL: Final = "plan changed"
_SETTINGS_DETAIL: Final = "settings "                  # `merge`: живой файл настроек не разбирается; дальше — его имя


def restore_why(code: str, detail: str = "") -> str:
    """Причина отказа восстановления словами — одна у чата и у сценария восстановления в терминале; код вне
    перечня — `WHY_UNNAMED`."""
    if code == "merge" and detail == _PLAN_CHANGED_DETAIL:
        return PLAN_CHANGED
    if code == "merge" and detail.startswith(_SETTINGS_DETAIL):
        return f"файл настроек {detail[len(_SETTINGS_DETAIL):]} на этом сервере не разбирается — исправь его и повтори; изменения отменены"
    return RESTORE_WHY.get(code, WHY_UNNAMED)


def failed_text(reason: str, os: str = "") -> str:
    """Восстановление из чата не прошло: `reason` — слова причины, `os` — строка текста системы
    готовой разметкой (пусто — без неё)."""
    head = f"⚠️ Восстановление из резервной копии не удалось: {esc_q(reason)}"
    return head + ("\n" + os if os else "")


# ── отчёт ────────────────────────────────────────────────────────────────────

def lost_row(device: Any, client: str, address: Any) -> str:
    """Устройство, которое не встало; `client` — имя профиля готовой разметкой."""
    return (f"устройство «{esc(device)}» профиля {client} не восстановлено: "
            f"его адрес <code>{esc(address)}</code> уже у устройства шлюза")


def report(when: str, slots: Sequence[tuple[str, str, str]], rows: Sequence[str], total: int,
           more: str = "") -> str:
    """Отчёт администратору после восстановления: итог по каждому шлюзу
    (`slots` — [(случай, шлюз, устройство снятого)] готовой разметкой) и
    устройства, которые не встали (`rows` — первые из `total`; хвост — `more`
    готовой ссылкой, пусто — словами)."""
    head = f"✅ Восстановлено из резервной копии от {when}"
    lines = []
    for case, gw, dev in slots:
        if case == "removed":
            lines.append(f"• {gw} — снят после создания резервной копии, она к нему не применена; устройство {dev} "
                         "осталось в твоём профиле — удали его, если не нужно")
            continue
        tail = " · ".join(x for x in (DONE_CASE.get(case, ""), WAITING) if x)
        lines.append(f"• {gw} — {tail}")
    parts = [head]
    if lines:
        parts.append("🛰 Шлюзы:\n" + "\n".join(lines))
    if total:
        out = [f"• {r}" for r in rows[:LOST_SHOWN]]
        rest = total - LOST_SHOWN
        if rest > 0:
            out.append(more or f"… и ещё {rest}")
        parts.append("\n".join(out))
    if any(case != "removed" for case, _gw, _dev in slots):
        parts.append("Свои домены шлюзов: добавленное после создания резервной копии сохранится, удалённое — вернётся")
    return "\n\n".join(parts)


def done_text(at_iso: str, slots: Sequence[tuple[str, str, str]], rows: Sequence[str], total: int, *,
              tz: tzinfo, ref_at: datetime | None, more: str = "") -> str:
    return report(iso_dt(at_iso, tz, ref_at, "?"), slots, rows, total, more)


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _slots(s: Shown) -> list[tuple[str, str, str]]:
    labels, cases = items(s, "labels"), items(s, "cases")
    out = []
    for i, g in enumerate(items(s, "gateways")):
        slot, name = entity(g)
        case = str(nth(cases, i))
        out.append((case, gw_ref(name, str(nth(labels, i)), slot=0 if case == "removed" else slot), gw_ref(name)))
    return out


def _rows(s: Shown) -> list[str]:
    profiles, addresses = items(s, "lost_profiles"), items(s, "lost_addresses")
    rows = []
    for i, device in enumerate(items(s, "lost_devices")[:LOST_SHOWN]):
        ident, name = entity(nth(profiles, i, None))
        client = ref("profile", ident, esc_q(name)) if ident else esc(name)
        rows.append(lost_row(device, client, nth(addresses, i)))
    return rows


def _more(total: int) -> str:
    rest = total - LOST_SHOWN
    return f"… {ref(MORE, 0, f'и ещё {rest}')}" if rest > 0 else ""


@template(ev.evt_backup_restore_done)
def _done(s: Shown) -> str:
    total = len(items(s, "lost_devices"))
    return done_text(text(s, "at"), _slots(s), _rows(s), total, tz=s.tz, ref_at=now(s.tz), more=_more(total))


@template(ev.evt_backup_restore_failed)
def _failed(s: Shown) -> str:
    code, detail = text(s, "reason"), text(s, "os")
    why = restore_why(code, detail)
    # машинное слово причины, уже сказанное словами, строкой текста системы не повторяется
    return failed_text(why, os_line(s) if why == restore_why(code) else "")
