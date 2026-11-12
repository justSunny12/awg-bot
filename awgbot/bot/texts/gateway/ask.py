"""ask.py — приглашения и вопросы человеку о документе с сервера AWG: ключи линка, конфиг аплинка, почта, настройки шлюза из бэкапа сервера; итоги, строка панели."""
from __future__ import annotations

from awgbot.bot import ui
from awgbot.render.gateway import own as _gw_own

from ..fmt import _e
from .common import mail_why, MAIL_FIX_TAIL

QUESTION_HUMAN = {"link": "ключи линка", "uplink": "конфиг аплинка", "admin": "аккаунты администратора",
                  "mail": "почта",
                  "keep": "настройки из бэкапа", "keep_dev": "настройки прежнего устройства",
                  "keep_same": "настройки шлюза с сервера AWG"}
QUESTION_STALE = {"mail": "ℹ️ Вопрос снят: ящик на шлюзе задан вручную",
                  "uplink": "ℹ️ Вопрос снят: аплинк на шлюзе поменяли вручную",
                  "admin": "ℹ️ Вопрос снят: аккаунты администратора на шлюзе поменяли вручную"}
LINK_KEYS_ACCEPTED = "🔑 Новые ключи приняты — линк переключится по команде сервера AWG"
UPLINK_APPLYING = "⏳ Применяю конфиг аплинка — бот шлюза пропадёт из Telegram на секунды"
MAIL_CHECKING_TOAST = "Проверяю подключение к почте…"
MAIL_CHECKING = "⏳ Проверяю параметры почты с сервера AWG: вход по IMAP и SMTP"
UPLINK_BUSY = "⏳ Обвязка шлюза сейчас применяется — нажми «🔐 Применить» через минуту"
QUESTION_ANSWERED = "Вопрос уже решён"
QUESTIONS_NONE = "Вопросы уже решены"
# одна пара кнопок на все вопросы «своё или с сервера» — подписи дословно в тексте
KEEP_LABEL, ACCEPT_LABEL = "⬅️ Оставить своё", "✅ Принять"
# копия настроек шлюза с сервера: после восстановления сервера и для нового устройства в слоте
RESTORE_KEEP_LABEL, RESTORE_ACCEPT_LABEL = "⬅️ Оставить текущие", "↩️ Вернуть из бэкапа"
DEVICE_KEEP_LABEL, DEVICE_ACCEPT_LABEL = "⬅️ Оставить по умолчанию", "↩️ Перенести настройки"
# тот же шлюз поставлен заново, а до первой связи с сервером в нём что-то поправили руками
SAME_KEEP_LABEL, SAME_ACCEPT_LABEL = "⬅️ Оставить текущие", "↩️ Применить с сервера"
GW_TOKEN_SWITCHED = _gw_own.TOKEN_SWITCHED


def _fp(fp: str) -> str:
    return f"<code>{_e(fp)}</code>" if fp else "<code>—</code>"


def _date(iso: str) -> str:
    from awgbot.render import timeutil
    return timeutil.iso_date_ui(iso, "?")                  # год — только не текущий


def keep_question_text(q: dict) -> str:
    """Настройки шлюза с сервера AWG — вопросом: после восстановления сервера
    (у того же или другого устройства), для нового устройства в слоте и для
    этого же шлюза, поставленного заново и поправленного до первой связи."""
    what = _e(", ".join(q.get("groups") or []) or "настройки бота шлюза")
    if q["section"] == "keep_same":
        at = _date(q.get("at", ""))
        return "\n".join([ui.head("💾 Настройки этого шлюза на сервере AWG"), "",
                          f"Настройки этого шлюза на сервере AWG от {at} отличаются от текущих: {what}.", "",
                          f"«{SAME_ACCEPT_LABEL}» — применятся настройки от {at}; «Оставить текущие» — "
                          "сервер AWG сохранит текущие настройки"])
    if q["section"] == "keep":
        frm = _date(q.get("from", ""))
        lead = (f"Сервер AWG восстановлен из резервной копии от {frm} — тогда в этом слоте было другое устройство, и "
                f"настройки у него другие: {what}." if q.get("other") else
                f"Сервер AWG восстановлен из резервной копии от {frm}. Настройки этого шлюза в нём другие: {what}.")
        return "\n".join([ui.head("💾 Настройки шлюза из резервной копии"), "", lead, "",
                          f"«{RESTORE_ACCEPT_LABEL}» — применятся настройки от {_date(q.get('at', ''))}; "
                          "«Оставить текущие» — сервер AWG сохранит текущие"])
    return "\n".join([ui.head("💾 Настройки прежнего устройства"), "",
                      "У сервера AWG есть настройки устройства, которое стояло в этом слоте до замены "
                      f"(на {_date(q.get('at', ''))}): {what}.", "",
                      f"«{DEVICE_ACCEPT_LABEL}» — применятся они; «Оставить по умолчанию» — шлюз останется "
                      "на настройках по умолчанию, сервер AWG сохранит их"])


_KEEP_WHAT = {"restore": "из резервной копии", "device": "прежнего устройства", "same": "с сервера AWG"}


def keep_answer_text(answer: dict) -> str:
    """Итог ответа на вопрос о настройках с сервера."""
    why = str(answer.get("why") or "")
    if answer.get("error"):
        return (f"⚠️ Настройки {_KEEP_WHAT.get(why, 'с сервера AWG')} не применены: {_e(answer['error'])} — "
                "остались текущие, вопрос остаётся")
    if not answer.get("accepted"):
        return "ℹ️ Настройки шлюза остались текущими — сервер AWG сохранил их"
    if why == "restore":
        return f"✅ Настройки шлюза вернулись к резервной копии от {_date(answer.get('from', ''))}"
    if why == "same":
        return f"✅ Настройки шлюза вернулись к сохранённым на сервере AWG от {_date(answer.get('at', ''))}"
    return "✅ Настройки прежнего устройства перенесены"


def keep_answer_failed(reason: str) -> str:
    """Всплывашка: ответ на вопрос о настройках не обработан — вопрос остаётся."""
    return f"⚠️ Ответ не принят: {reason} — вопрос остаётся, ответь ещё раз"


def cfg_question_text(q: dict) -> str:
    """Вопрос по правилу «молча или вопрос»: что отличается — без единого
    значения (ни адресов, ни паролей в чате нет), цена каждого ответа."""
    if q["section"] in ("keep", "keep_dev", "keep_same"):
        return keep_question_text(q)
    if q["section"] == "link":
        price = ("Линк переключится — РФ-доступ у всех прервётся на секунды; не поднимется за 90 с — вернутся прежние ключи"
                 if q.get("carries") else "Линк переключится; не поднимется за 90 с — вернутся прежние ключи")
        return "\n".join([
            ui.head("🔑 Новые ключи линка с сервера AWG"),
            f"Отпечаток {_fp(q.get('fp', ''))} — сверь с карточкой шлюза в боте сервера AWG. {price}"])
    if q["section"] == "uplink":
        device = f"<code>{_e(q['device'])}…</code>" if q.get("device") else "<code>—</code>"
        return "\n".join([
            ui.head("🔐 Новый конфиг аплинка с сервера AWG"),
            f"Ключ устройства {device} · отпечаток {_fp(q.get('fp', ''))} — сверь с карточкой шлюза в боте "
            "сервера AWG. Аплинк переподнимется — бот шлюза пропадёт из Telegram на секунды; "
            "не поднимется за 60 с — вернётся прежний"])
    if q["section"] == "admin":
        return admin_question_text(q)
    differs = ", ".join(q.get("differs") or ["ящик"])        # почта
    return "\n".join([
        ui.head("✉️ Почта на шлюзе отличается от почты сервера AWG"),
        f"Различия: {_e(differs)}",
        f"«{ACCEPT_LABEL}» — ящик шлюза заменится после проверки; «{KEEP_LABEL}» — сервер AWG "
        "не спросит снова, пока не сменит свою почту"])


def _account(b: dict) -> str:
    """Аккаунт Telegram в вопросе: номер — всегда (по нему сверяют), «@имя» — если оно известно."""
    handle = str(b.get("h") or "")
    return f"<code>{_e(str(b.get('s') or ''))}</code>" + (f" (@{_e(handle)})" if handle else "")


def admin_question_text(q: dict) -> str:
    """Аккаунты администратора с сервера AWG: какие добавятся и какие уберутся —
    до принятия ничего не меняется."""
    lines = [ui.head("👤 Аккаунты администратора с сервера AWG"),
             "Сервер AWG называет администратором шлюза другие аккаунты Telegram."]
    if q.get("adds"):
        lines.append("Добавятся: " + ", ".join(_account(b) for b in q["adds"]))
    if q.get("drops"):
        lines.append("Уберутся: " + ", ".join(_account(b) for b in q["drops"]))
    lines.append(f"«{ACCEPT_LABEL}» — управлять шлюзом в этом чате смогут только названные аккаунты; "
                 f"«{KEEP_LABEL}» — сервер AWG не спросит снова, пока не сменит их")
    return "\n".join(lines)


def cfg_answer_text(section: str, accepted: bool, note: dict | None) -> str:
    """Итог решения — правкой сообщения вопроса."""
    note = note or {}
    if section == "link":
        return LINK_KEYS_ACCEPTED if accepted else "ℹ️ Ключи линка остались прежними"
    if section == "admin":
        if not accepted:
            return "ℹ️ Аккаунты администратора остались прежними — сервер AWG не спросит снова, пока не сменит их"
        if note.get("state") == "fail":
            return f"⚠️ Аккаунты администратора не заменены: {_e(str(note.get('why') or 'ошибка'))}"
        return "✅ Аккаунты администратора шлюза заменены"
    if section == "uplink":
        if not accepted:
            return "ℹ️ Аплинк остался прежним"
        if note.get("state") == "fail":
            why = _e(str(note.get("why") or "ошибка"))
            if note.get("how") == "reverted":
                return "⚠️ Новый конфиг аплинка не поднялся — вернул прежний"
            if note.get("how") == "revert_failed":
                back = _e(str(note.get("back_why") or note.get("why") or "ошибка"))
                return (f"🔴 Новый конфиг аплинка не поднялся, прежний вернуть не удалось: {back}. "
                        "Загляни в «🩺 Здоровье»; связь с сервером AWG может пропасть")
            return f"⚠️ Новый конфиг аплинка не применён: {why}"
        return "✅ Новый конфиг аплинка применён"
    if not accepted:                                     # почта
        return "ℹ️ Почта шлюза осталась прежней — сервер AWG не спросит снова, пока не сменит свою"
    if note.get("state") == "ok":
        return "✉️ Почта с сервера AWG принята: IMAP и SMTP отвечают, вход выполнен"
    return f"⚠️ Почта с сервера AWG принята, но не работает: {mail_why(note.get('why') or '')}. " + MAIL_FIX_TAIL


def cfg_pending_line(sections) -> str:
    """«⏳ Ждут решения: почта, настройки из бэкапа» — в порядке очереди; пусто — строки нет."""
    names = [QUESTION_HUMAN.get(s, s) for s in sections]
    return f"⏳ Ждут решения: {', '.join(names)}" if names else ""
