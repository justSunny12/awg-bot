"""_token.py — токен бота шлюза с сервера AWG: getMe новым токеном (токен живой), запись в env,
перезапуск агента после ответа серверу.

Токен меняют аварийно: утёк — отозвали в BotFather, вписали новый на сервере
AWG («⚙️ Настройки → 🔧 Сервис → 🤖 Токен бота»). Старый токен к этому моменту
мёртв, бот шлюза из Telegram пропал — новый может довезти только канал. Бот
может быть и другим: что он не сервера AWG и не чужого шлюза, проверил сервер;
агент проверяет, что токен живой (getMe назвал тот же id, что в токене).
Записали — ответ серверу, затем перезапуск агента вне своего cgroup. В Telegram
модуль сам не ходит: getMe — портом.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Final

from awgbot.agent.gw._kit import Rec, log
from awgbot.common import idwire
from awgbot.common.gwchan import id1

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

CFG_TOKEN_NOTE_KEY: Final = "cfg_token_note"   # после перезапуска — сказать в чат, что бот на новом токене


def join_waits(c: "Cfg") -> bool:
    """Сопряжение после кода ждёт полного старта агента (accepted / linked)."""
    st = c.p.svc.join_state()
    return st is not None and st.get("state") in ("accepted", "linked")


def token_apply(c: "Cfg", value: Rec) -> Rec:
    """{"state": same | applied | failed | retry, "error"}. applied — env
    переписан, нужен перезапуск агента (его делает клиент канала после
    ответа серверу)."""
    s = c.p.svc
    new = str(value.get("value") or "").strip()
    cur = c.p.host.bot_token()
    if new and new == cur and join_waits(c):
        # агент, стоявший раньше (подключён заново), с тем же ботом: токен тот же, но
        # конец сопряжения наступает только на старте полного агента
        log.info("gateway: токен бота тот же — перезапуск, чтобы довести подключение командой")
        return {"state": "applied", "error": ""}
    if not new or new == cur:
        return {"state": "same", "error": ""}
    how, bot_id = s.token_getme(new)
    if how == "net":
        return {"state": "retry", "error": "Telegram не ответил на проверку нового токена"}
    if how == "bad" or str(bot_id) != new.split(":", 1)[0]:
        return {"state": "failed", "error": "Telegram не принял новый токен"}
    try:
        s.token_write(new)
    except OSError as e:
        return {"state": "failed", "error": f"файл настроек агента не переписан ({e})"}
    c.p.db().set_state(CFG_TOKEN_NOTE_KEY, "1")
    log.info("gateway: токен бота сменён с сервера AWG — агент перезапустится")
    return {"state": "applied", "error": ""}


def bot_apply(c: "Cfg", value: Rec) -> Rec:
    """Раздел `bot` новой формы (и `token` прежней, приведённый к нему): с
    токеном — тот же путь, что у токена; «без бота» — строка BOT_TOKEN прочь из
    env агента, перезапуск после ответа серверу. Ответ — как у токена."""
    if value.get("p"):
        return c.p.svc.token_apply({"value": str(value.get("token") or "")})
    if not c.p.host.bot_token():
        return {"state": "same", "error": ""}            # бота и так нет
    try:
        c.p.svc.token_drop()
    except OSError as e:
        return {"state": "failed", "error": f"файл настроек агента не переписан ({e})"}
    log.info("gateway: бот шлюза выключен с сервера AWG — агент перезапустится")
    return {"state": "applied", "error": ""}


def bot_print(c: "Cfg") -> str:
    """Отпечаток раздела `bot` по стоящему: токен в настройках процесса — бот
    с ним, нет — «без бота»."""
    token = str(c.p.host.bot_token() or "").strip()
    return id1.bot_print({"p": idwire.PROVIDER, "token": token} if token else {"p": ""})


def note_pending(c: "Cfg") -> bool:
    """После перезапуска: бот поднялся на токене с сервера — надо сказать."""
    return bool(c.p.db().get_state(CFG_TOKEN_NOTE_KEY))


def note_clear(c: "Cfg") -> None:
    """Сказали — метку прочь (не дошло — останется до следующего старта)."""
    c.p.db().set_state(CFG_TOKEN_NOTE_KEY, "")
