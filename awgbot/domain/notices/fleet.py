"""fleet.py — часть пакета notices (см. __init__): уведомления набора
обновлений — догон и следование шлюзов, откат сервера сторожем (чат бота
сервера AWG) и строки агента о команде сервера (чат бота шлюза).

Без звука все: о ходе набора говорит живое сообщение, эти — после него или
вне хода. Без точки в конце; команды — моноширинным.
"""
from __future__ import annotations

from awgbot.util.textfmt import _e
from awgbot.render import words as _words
from awgbot.render.gateway import own as _gw_own
from awgbot.render.gateway import server as _gw_words

from .backup import gw_ref
from .updates import _ver

JOURNAL = "<code>journalctl -u awg-bot -o short-iso</code>"

# повторы догона: через сколько — словами (в тексте) и секундами (такт)
RETRY_WORDS = _gw_words.RETRY_WORDS


def gw_caught_up(name: str, label: str, tag: str, *, slot: int = 0, bot_username: str = "") -> str:
    """Шлюз вышел на связь и догнал выпуск набора."""
    return _gw_words.caught_up(gw_ref(name, label, slot=slot, bot_username=bot_username), tag)


def gw_followed_down(name: str, label: str, tag: str, *, slot: int = 0, bot_username: str = "") -> str:
    """После понижения: агент новее выпуска набора вернулся к нему."""
    return _gw_words.followed_down(gw_ref(name, label, slot=slot, bot_username=bot_username), tag)


def gw_followed_up(name: str, label: str, tag: str, *, slot: int = 0, bot_username: str = "") -> str:
    """Следование вверх: сервер AWG обновили мимо кнопки — шлюз за ним."""
    return _gw_words.followed_up(gw_ref(name, label, slot=slot, bot_username=bot_username), tag)


def gw_catchup_given_up(name: str, label: str, tag: str, reason: str, *, slot: int = 0,
                        bot_username: str = "") -> str:
    """Догон не удался в последний раз: повторов больше нет."""
    return _gw_words.catchup_given_up(gw_ref(name, label, slot=slot, bot_username=bot_username), tag, reason)


def gw_catchup_failed(name: str, label: str, tag: str, reason: str, tries: int, *,
                      slot: int = 0, bot_username: str = "") -> str:
    """Догон не удался — когда повтор."""
    return _gw_words.catchup_failed(gw_ref(name, label, slot=slot, bot_username=bot_username), tag, reason, tries)


def _guard_window(minutes: int | None) -> str:
    """«за N минут» окна сторожа: названное вызывающим или из настроек
    (updates.guard_minutes — то же значение, по которому решал сторож)."""
    if minutes is None:
        from awgbot.domain.selfupdate.marks import guard_minutes
        minutes = guard_minutes()
    from awgbot.render import updates as _render
    return _render.guard_window(int(minutes))


def server_rolled_back(tag: str, prev: str, minutes: int | None = None) -> str:
    """Сторож вернул прежнюю версию сервера AWG."""
    if minutes is None:
        from awgbot.domain.selfupdate.marks import guard_minutes
        minutes = guard_minutes()
    from awgbot.render import updates as _render
    return _render.rolled_back(tag, prev, int(minutes))


def server_silent(minutes: int | None = None) -> str:
    """Причина отката набора: сторож вернул прежнюю версию сервера AWG."""
    return f"обновлённый сервер AWG не вышел на связь за {_guard_window(minutes)}"


def agent_silent(minutes: int | None = None) -> str:
    """Причина отказа агента: сторож шлюза вернул прежнюю версию (окно — настройка шлюза)."""
    return f"обновлённый агент не вышел на связь за {_guard_window(minutes)}"


SERVER_STEP_NOT_APPLIED = "обновление сервера AWG не применилось — работает прежняя версия"
SERVER_STEP_LATE = "обновление сервера AWG не закончилось за 20 минут"
SERVER_NOT_BACK = "прежняя версия сервера AWG не вернулась"
# Причина отказа отката сервера, занятого резервом, — теми же словами, что отказ `awg-bot rollback`
# (tools/rsvbusy.py): итог набора и терминал говорят об одном состоянии одинаково
SERVER_HELD_GUEST = "здесь сейчас пользователи и бот «{name}» — откат сервера AWG после их возврата к нему"
SERVER_HELD_AWAY = "пользователи этого сервера сейчас у резерва «{name}» — откат сервера AWG после их возврата"
GW_NO_ANSWER = "шлюз на связи, но не ответил за 30 минут"
GW_REVERT_NO_ANSWER = "шлюз на связи, но не ответил на откат за 30 минут"
NEEDS_GW = "серверу AWG нужны агенты шлюзов новее, чем в выпуске"
NO_PREV = "прежней версии сервера AWG нет — откатывать некуда"
# Ступень сервера не запустилась — по коду отказа применения: что именно сказали сеть,
# GitHub или исключение, пишет строка журнала шага
SERVER_APPLY_FETCH_FAILED = "архив выпуска не скачался или sha256 не совпал"
SERVER_APPLY_INTERNAL = "сбой запуска обновления — подробности в журнале"


# Причины неудачи шага или отката набора по коду (`Reason` модуля набора): слова без данных.
# Отказ ступени сервера (`server_apply_failed`) сюда не входит — его слова строятся по коду
# отказа применения и его данным (domain/fleet/words.py).
REASON_FIXED = {
    "gw_no_answer": GW_NO_ANSWER,
    "gw_revert_no_answer": GW_REVERT_NO_ANSWER,
    "server_step_late": SERVER_STEP_LATE,
    "server_step_not_applied": SERVER_STEP_NOT_APPLIED,
    "needs_gw": NEEDS_GW,
    "server_not_back": SERVER_NOT_BACK,
    "server_no_prev": NO_PREV,
}
REASON_HELD = {"server_held_away": SERVER_HELD_AWAY, "server_held_guest": SERVER_HELD_GUEST}


def reason_words(why: str, detail: str = "", minutes: int | None = None, peer: str = "") -> str:
    """Слова причины по коду и её полям: окно сторожа, имя второго сервера; слова шлюза
    (`gateway`) и неизвестный код — сам `detail`."""
    if why in REASON_FIXED:
        return REASON_FIXED[why]
    if why == "server_silent":
        return server_silent(minutes)
    if why in REASON_HELD:
        return REASON_HELD[why].format(name=peer)
    return detail


# ── агент шлюза ──────────────────────────────────────────────────────────────

def agent_updating(tag: str) -> str:
    """Строка панели агента, пока идёт обновление."""
    return f"⬆️ Обновляюсь до {_e(_ver(tag))} по команде сервера AWG"


def agent_updated(tag: str) -> str:
    """После обновления — одна строка вместо списка изменений."""
    return _gw_own.updated(tag)


def agent_update_failed(tag: str, prev: str, reason: str, server_bot: dict | None = None,
                        state: str = "rolled_back", why: str = "", tries: int = 0) -> str:
    """Неудача — строка панели до следующего удачного и уведомление. Обновлённый
    агент не вышел на связь (rolled_back) — «вернулся на»; до перезапуска не
    дошло (refused, failed) — «не выполнено, остался на». Команда вне хода
    (догон, следование): сервер AWG повторит сам — через сколько (tries —
    прошлых неудач) или уже не будет."""
    server = _words.linked(_gw_own.SERVER_CHAT, chats={"server_bot": server_bot})
    where = _gw_own.where_fleet(server)
    if why in ("catchup", "follow"):
        where = _gw_own.where_retry(server, tries) if tries < len(RETRY_WORDS) else _gw_own.where_final(server)
    return _gw_own.update_failed(tag, prev, reason, state, where)


def agent_reverted(prev: str, tag: str) -> str:
    """Откат набора по команде сервера."""
    return _gw_own.reverted(prev, tag)


# ── восстановление бэкапа = переход на выпуск бэкапа ─────────────────────────

def restore_version_line(kind: str, cur: str, ver: str) -> str:
    """Строка версии в плане восстановления (первой после заголовка). kind — down | up."""
    cur, ver = _e(_ver(cur)), _e(_ver(ver))
    if kind == "down":
        return (f"♻️ Версия: сейчас {cur}, резервная копия снята на {ver} — сервер AWG сначала вернётся на {ver} "
                f"(выпуск с GitHub, sha256 сверю с резервной копией), затем восстановится; шлюзы перейдут на {ver} следом")
    return (f"♻️ Версия: сейчас {cur}, резервная копия снята на {ver} — сервер AWG сначала обновится до {ver}, затем "
            f"восстановится; шлюзы перейдут на {ver} следом")


def restore_withdrawn_line(ver: str, reason: str) -> str:
    """Хвост строки версии: выпуск бэкапа помечен снятым."""
    return (f"⚠️ Выпуск {_e(_ver(ver))} снят: {_e(reason)}. Восстановить можно, но после восстановления лучше "
            "обновиться кнопкой «⬆️ Обновить»")


# отказы осмотра бэкапа (после «⚠️ Файл не принят: »)
def restore_not_release(ver: str) -> str:
    return f"резервная копия снята на сборке не из выпуска ({_ver(ver)}) — восстановить её можно только на той же версии"


def restore_no_release(ver: str) -> str:
    v = _ver(ver)
    return f"выпуска {v} на GitHub нет — восстановить эту резервную копию можно только на {v}, поставив её вручную"


def restore_other_digest(ver: str) -> str:
    return (f"выпуск {_ver(ver)} на GitHub не совпадает с тем, на котором снята резервная копия (sha256 другой) — "
            "переходить на него не буду")


def restore_github_down(ver: str) -> str:
    return f"не удалось проверить выпуск {_ver(ver)} на GitHub — попробуй позже"


def restore_fetch_failed(ver: str) -> str:
    """После «♻️ Восстановить»: выпуск бэкапа не скачался или не сошёлся sha256."""
    return f"выпуск {_ver(ver)} с GitHub не скачался — попробуй позже"


def restore_not_launched(reason: str) -> str:
    """После «♻️ Восстановить»: выпуск бэкапа не получен — ничего не запущено,
    вопрос остаётся."""
    return f"⚠️ Восстановление не запущено: {_e(reason)}"


def restore_up_requires(ver: str, req: str) -> str:
    """Отказ: выпуск бэкапа новее, но ставится только с минимума выше текущей."""
    return (f"выпуск {_ver(ver)} ставится только с {_ver(req)} и новее — сначала обнови сервер AWG до "
            f"{_ver(req)} кнопкой «⬆️ Обновить», затем восстанови резервную копию")


def restore_other_generation(ver: str, gen: int, here: int) -> str:
    """Отказ: выпуск бэкапа — на другом поколении AmneziaWG."""
    return (f"выпуск {_ver(ver)} несёт AmneziaWG поколения {int(gen)}, на сервере AWG — поколения {int(here)}: "
            "восстановление с переходом между поколениями не ведётся")


def restore_meta_bad(ver: str) -> str:
    return f"метаданные выпуска {_ver(ver)} на GitHub не прочитаны — переходить на него не буду"


def restore_version_done(ver: str) -> str:
    """Строка в отчёте после восстановления с переходом."""
    from awgbot.render import restore as _restore
    return _restore.version_done_line(ver)


def restore_version_failed(ver: str, reason: str, cur: str) -> str:
    """Отказ перехода (новым процессом, прежняя версия)."""
    from awgbot.render import restore as _restore
    return _restore.version_failed_text(ver, reason, cur)
