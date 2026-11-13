"""backup.py — часть пакета settings (см. __init__): бэкапы и восстановление."""

from __future__ import annotations

from awgbot.bot import ui
from awgbot.render import timeutil
from ..fmt import _e, details


# ── 💾 Бэкапы ────────────────────────────────────────────────────────────────

def settings_backup_text(encryption: bool = False, channel: str = "telegram", br=None, *,
                         has_slots: bool = False, slot_lines=(), held=None) -> str:
    """Бэкапы сервера AWG. Без фразы — только предупреждение (раздел держит
    одну кнопку «🔐 Шифрование»): открытых копий нет; с фразой — расписание,
    блок шлюзов и строки по слотам (slot_lines — готовые строки). `held` —
    настройки раздела, прочитанные экраном у агента; нет — из файла настроек."""
    from awgbot.common import settings
    from awgbot.domain.notices import backup as nb
    s = settings if held is None else held
    on = s.get_bool("app.scheduler.backup_enabled", True)
    if not encryption:
        return ui.head("💾 Бэкапы", meta=["🔓 ключевая фраза не задана"]) + "\n" + nb.no_phrase_line(has_slots)
    lines = [ui.head("💾 Бэкапы", ui.tick(on) + (" вкл" if on else " выкл"), meta=["🔐 ключевая фраза задана"])]
    if on:
        day, hour = s.get_int("app.scheduler.backup_day", 1), s.get_int("app.scheduler.backup_hour", 12)
        where = "на e-mail" if str(channel or "").lower() == "email" else "в этот чат"
        lines.append(f"Каждое {day}-е число в {timeutil.fmt_hour_ui(hour)} → {where}")
    if has_slots:
        lines.append(nb.GATEWAYS_IN_BACKUP)
        lines.extend(x for x in slot_lines if x)
    lines.append("Восстановить — пришли боту файл резервной копии (.tgz.enc)")
    return "\n".join(lines)


def restore_offer_plan(plan, bot_username: str = "") -> str:
    """Вопрос перед восстановлением — план (тот же текст печатает терминал)."""
    from awgbot.domain.notices import backup as nb
    return nb.restore_plan(plan, bot_username=bot_username)


def restore_plan_text(plan, bot_username: str = "") -> str:
    """Вопрос перед восстановлением по плану из ответа модуля копий (`RestorePlan`) — тот же текст, что
    `restore_offer_plan` по плану прежнего вида: тексту плана нужны те же поля и два вопроса к плану (слот
    по номеру, слоты из копии целиком), переход на выпуск — с ключами, которые читает строка версии."""
    from types import SimpleNamespace
    slots = [SimpleNamespace(slot=s.slot, case=s.case, name=s.name, label=s.label, link_if=s.link_if)
             for s in plan.slots]
    rel = plan.release
    release = {} if rel is None else {"kind": rel.kind, "tag": rel.tag, "version": rel.version,
                                      "from": rel.installed, "digest": rel.digest, "withdrawn": rel.withdrawn,
                                      "error": ""}
    view = SimpleNamespace(line=plan.line, empty=plan.empty, slots=slots,
                           replaced=(plan.replaced_profiles, plan.replaced_devices), expired_now=plan.expired_now,
                           host_copy=plan.host_copy, host_cur=plan.host_cur, first_slot_back=plan.first_slot_back,
                           created_at=plan.created_at, release=release,
                           slot=lambda n: next((s for s in slots if s.slot == n), None),
                           copy_slots=lambda: [s.slot for s in slots if s.case == "restored"])
    return restore_offer_plan(view, bot_username)


def restore_rejected(error: str) -> str:
    """Отказ словами осмотра; команда терминала — моноширинным."""
    from awgbot.domain.backup.inspect import TERMINAL
    return f"⚠️ Файл не принят: {_e(error)}".replace(_e(TERMINAL), f"<code>{_e(TERMINAL)}</code>")


RESTORE_ALREADY = "♻️ Уже восстанавливаю — бот перезапустится и пришлёт отчёт"
# причина в «⚠️ Восстановление не запущено: …» — замок установки занят
RESTORE_INSTALL_BUSY = "сейчас идёт обновление, фиксация или откат — нажми «♻️ Восстановить» через несколько минут"
RELAY_RESTORING = "сервер AWG уже восстанавливается из резервной копии — дождись окончания"


def relay_source(ref: str) -> str:
    """Строка над планом: бэкап пришёл не из этого чата, а через шлюз."""
    return f"📥 Резервная копия получена от шлюза {ref}"


def relay_ask_failed(reason: str) -> str:
    """Бэкап годится, а вопрос в чат бота сервера не ушёл (Telegram) — причина для
    чата шлюза; ссылку на чат бота сервера ставит агент (он знает бота из role)."""
    return (f"файл резервной копии подходящий, но вопрос в чат бота сервера AWG не отправлен: {reason} — пришли резервную копию "
            "в чат бота сервера")
RESTORE_REPLACED = "Не актуально: прислан новый файл резервной копии"            # финишер прежнего вопроса (stale_finisher)
RESTORE_OTHER_FILE = "Эта кнопка — от прежнего файла: восстанавливай из последнего вопроса"


def restore_failed(reason: str) -> str:
    """Восстановление из чата не прошло — ничего не изменилось."""
    from awgbot.render import restore as _restore
    return _restore.failed_text(reason)


def restore_not_launched(reason: str) -> str:
    """После «♻️ Восстановить»: ничего не запущено, вопрос остаётся (кроме отказа
    запуска службой хоста) — те же слова, что у уведомлений набора о восстановлении."""
    return f"⚠️ Восстановление не запущено: {_e(reason)}"


RESTORE_STARTED = "♻️ Восстанавливаю из резервной копии — бот перезапустится и через несколько секунд пришлёт отчёт"


def restore_done_report(created_at_iso: str, report: dict, bot_username: str = "", *, version: str = "",
                        snap: str = "") -> str:
    """Отчёт после восстановления: итог по шлюзам и устройства, которые не встали;
    version — восстановление шло с переходом на выпуск бэкапа (строка об этом)."""
    from awgbot.domain.notices import backup as nb
    from awgbot.render import restore as _restore
    return _restore.with_version(nb.restore_report(created_at_iso, report or {}, bot_username=bot_username, snap=snap),
                                 version)


def email_not_configured(sec: str = "notify") -> str:
    """Ящика нет, а он нужен: вопрос называет, зачем; кнопка «✉️ Подключить
    ящик» стоит рядом — путь по меню не нужен."""
    if sec == "backup":
        return "✉️ Чтобы резервные копии уходили на e-mail, нужен подключённый ящик. Подключить сейчас?"
    return "✉️ Для аварий на e-mail нужен подключённый ящик. Подключить сейчас?"


def backup_needs_encryption(br=None) -> str:
    return ("По почте уходят только шифрованные копии: в базе приватные ключи устройств. Задай ключевую фразу "
            "в «🔐 Шифрование»")


def backup_encryption_text(mode: str, br) -> str:
    """Экран «Шифрование»: состояние и правила; «вне сервера» — роли."""
    state = "🔐 ключевая фраза задана" if mode == "passphrase" else "🔓 ключевая фраза не задана — резервные копии не делаются"
    return (ui.head("🔐 Шифрование резервных копий", state) + "\n"
            f"Ключевую фразу знаешь только ты — храни вне {br.host_gen}, без неё резервную копию не открыть"
            + details("Бот принимает ключевую фразу сообщением, тут же удаляет и никогда не показывает обратно. "
                      "Смена ключевой фразы не перешифровывает старые резервные копии: из чата бот расшифровывает только "
                      "текущей фразой, а из резервной копии с прежней фразой можно восстановиться в терминале сервера — "
                      "<code>sudo awg-bot restore &lt;файл&gt;</code>. Не теряй прежнюю фразу, пока такие "
                      "резервные копии нужны"))


BACKUP_ASK_PASSPHRASE = ui.prompt("🔐 Ключевая фраза", "не короче 8 символов; сообщение удалю сразу после приёма")
BACKUP_ASK_PASSPHRASE_AGAIN = "Повтори ключевую фразу ещё раз — так исключим опечатку"
BACKUP_PASSPHRASE_MISMATCH = "⚠️ Ключевые фразы не совпали — начнём заново: пришли ключевую фразу"
BACKUP_PASSPHRASE_SET = "✅ Ключевая фраза задана — следующие копии уйдут шифрованными"


def backup_when_prompt(day: int, hour: int) -> str:
    """Текущее расписание читается как на экране, вводимые числа — моноширинным:
    «<code>1</code>-е, <code>12</code>:00 (UTC+5)»; через пробел они и есть ввод «день час»."""
    return (ui.head("✏️ День и час автобэкапа",
                    meta=[f"сейчас <code>{int(day)}</code>-е, <code>{int(hour):02d}</code>:00{timeutil.tz_tail()}"])
            + f"\n\nПришли день месяца (1–28) и час по {timeutil.tz_label()} (0–23) через пробел, например "
              f"<code>5 3</code> — 5-е число, {timeutil.fmt_hour_ui(3)}")


def backup_when_changed(old: tuple[int, int], new: tuple[int, int]) -> str:
    """Итог ввода: «✅ Автобэкап: 1-е, 12:00 → 5-е, 03:00 (UTC+5)» — одна метка
    в конце: повторяющееся время, пояс один."""
    return (f"✅ Автобэкап: {old[0]}-е, {timeutil.fmt_hour_ui(old[1], label=False)} → "
            f"{new[0]}-е, {timeutil.fmt_hour_ui(new[1])}")


BACKUP_WHEN_BAD = "⚠️ Нужны два числа: день месяца 1–28 и час 0–23, например <code>1 12</code>"


BACKUP_PREPARING = "Готовлю резервную копию…"           # всплывашка «💾 Сделать сейчас», пока копия снимается


def backup_no_phrase(has_slots: bool) -> str:
    """«Сделать сейчас» без ключевой фразы: копию не снять (всплывашка и строка) — те же слова, что в разделе."""
    from awgbot.domain.notices import backup as nb
    return nb.no_phrase_line(has_slots)


def backup_busy_toast(kind: str, name: str) -> str:
    """«Сделать сейчас», пока копия ждёт: подключение шлюза командой, смена ключей линка или приглашение
    второго сервера (`Busy.kind` модуля копий: join, rekey, pair) — прежняя всплывашка; у приглашения
    имени нет, вместо него — «второй сервер», как называл его прежний слой."""
    from awgbot.domain.notices import backup as nb
    return nb.rekey_wait_toast("второй сервер" if kind == "pair" else name, joining=kind != "rekey")


def copy_caption(caption, partial: bool, bot_username: str = "") -> str:
    """Подпись копии в чате по снятой копии модуля копий (`Made.caption`, `Made.partial`) — те же слова,
    что строил прежний слой: дата — «сейчас» в момент подписи, шлюзы — ссылкой на карточку, пока слот
    есть, кто не на связи — с датами, копия по событию — причиной в заголовке."""
    from awgbot.domain.notices import backup as nb
    from awgbot.render import timeutil as tu
    refs: list[str] = []
    offline: list[tuple[str, str, str]] = []
    away = {o.gateway.slot: o for o in caption.offline}
    for g in caption.gateways:
        ref = nb.gw_ref(g.name, g.label, slot=g.slot, bot_username=bot_username)
        refs.append(ref)
        off = away.get(g.slot)
        if off is not None:
            offline.append((ref, off.seen, off.keep_at))
    why = [{"kind": w.kind,
            "ref": nb.gw_ref(w.gateway.name, w.gateway.label, slot=w.gateway.slot if w.gateway.live else 0,
                             bot_username=bot_username) if w.gateway is not None else ""}
           for w in caption.why]
    return nb.backup_caption(tu.fmt_dt_ui(tu.now(), year=True), refs, offline, nb.event_tail(why), partial=partial)


def backup_not_sent(reason: str) -> str:
    """«Сделать сейчас»: файл собран, а Telegram его не принял — сказать, почему."""
    return f"⚠️ Резервная копия не отправлена в чат: {_e(reason)}"


def backup_mailed(address: str, n: int = 1) -> str:
    return f"📨 Резервная копия отправлена на <code>{_e(address)}</code>"
