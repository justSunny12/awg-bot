"""hosts.py — слова о каждом хосте при обновлении парка: строка шлюза, строка сервера AWG, кто обновлялся, чего ждёт ход.
Состояния считает бот (`bot/fleet/hosts.py`); экран «⬆️ Обновления» и живое сообщение хода говорят одними словами."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.words import esc_q, ver

SERVER: Final = "🖥 Сервер AWG"
QUEUE: Final = "🟡 ждёт очереди"
UPDATING: Final = "🟡 обновляется"
LOST: Final = "🟡 пропал посреди обновления, доведётся на связи"
OUTSIDE: Final = "🟡 выполняет другую команду, жду её итога"
# чего ждёт ход — после «ждёт: »
WAIT_RELEASES: Final = "список выпусков ещё не перечитан"
WAIT_BACK: Final = "шлюзы ещё не вышли на связь"


def _v(version: str) -> str:
    return esc_q(ver(version))


def _why(reason: str) -> str:
    return f": {reason}" if reason else ""


def _away(seen: str) -> str:
    """«не на связи с 12.09 18:00»; когда был — не узнать, без срока."""
    return "🟡 не на связи" + (f" с {seen}" if seen else "")


def gateway(state: str, *, tag: str = "", prev: str = "", reason: str = "", seen: str = "", again: str = "") -> str:
    """Что со шлюзом — значением его строки (HTML); сказать нечего — пусто. `reason` — причина словами (готовый HTML),
    `seen` — когда был на связи, `again` — когда повтор."""
    if state == "done":
        return f"✅ {_v(tag)}"
    if state == "old":
        return f"✅ {_v(tag)}"
    if state == "offline":
        return f"{_away(seen)}, обновится позже"
    if state == "stayed":
        return f"{_away(seen)}, остался на {_v(prev)}"
    if state == "lost_back":
        return f"🟡 пропал посреди обновления, вернётся на {_v(prev)}, когда подключится"
    if state == "absent":
        return f"{_away(seen)}, вернётся на {_v(prev)}, когда подключится"
    if state == "reverting":
        return f"↩️ возвращается на {_v(prev)}"
    if state == "reverted":
        return f"↩️ вернул {_v(prev)}"
    if state == "failed":
        return f"⚠️ не обновился, вернул {_v(prev)}{_why(reason)}"
    if state == "rfailed":
        return f"⚠️ не вернулся на {_v(prev)}{_why(reason)}"
    if state == "retry":
        return f"⚠️ не обновился{_why(reason)}" + (f" — повтор {again}" if again else "")
    if state == "given_up":
        return f"⚠️ не обновился{_why(reason)}"
    return {"updating": UPDATING, "queue": QUEUE, "lost": LOST, "outside": OUTSIDE}.get(state, "")


def server(state: str, *, tag: str, prev: str, reason: str = "", wait: str = "") -> str:
    """Что с сервером AWG — значением его строки: `tag` — цель хода (у ждущего своей очереди вернуться — выпуск, на
    котором он стоит), `prev` — версия до хода."""
    if state == "done":
        return f"✅ {_v(tag)}"
    if state == "wait":
        return f"🟡 ждёт: {wait}" if wait else QUEUE
    if state == "reverting":
        return f"↩️ возвращается на {_v(prev)}"
    if state == "reverted":
        return f"↩️ вернул {_v(prev)}"
    if state in _TURNS:
        return f"🟡 {_v(tag)}, вернётся {_TURNS[state]}"
    if state == "failed":
        return f"⚠️ не обновился, вернул {_v(prev)}{_why(reason)}"
    if state == "kept":
        return f"⚠️ не обновился, остался на {_v(prev)}{_why(reason)}"
    if state == "rfailed":
        return f"⚠️ не вернулся на {_v(prev)}{_why(reason)}"
    if state == "old":
        return f"✅ {_v(prev)}"
    return {"updating": UPDATING, "queue": QUEUE}[state]


_TURNS: Final = {"next": "следующим", "last": "последним", "turn": "в свою очередь"}


def who(main: bool, gateways: int) -> tuple[str, bool]:
    """(кто обновлялся или вернулся — в середине фразы, их несколько): «сервер AWG и шлюз»; никого — пусто."""
    some = "шлюз" if gateways == 1 else "шлюзы" if gateways else ""
    if main:
        return (f"сервер AWG и {some}", True) if some else ("сервер AWG", False)
    return some, gateways > 1


def returned(many: bool) -> str:
    return "вернулись" if many else "вернулся"


def prior(version: str, many: bool) -> str:
    """Куда вернулись: выпуск; у каждого свой (`version` пусто) — без него."""
    return _v(version) if version else "прежние версии" if many else "прежнюю версию"


def wait_outside(names: Sequence[str]) -> str:
    """Ход ждёт шлюз, занятый командой вне хода; `names` — готовый HTML имён, пусто — имени нет."""
    return f"{names[0] if names else 'шлюз'} выполняет другую команду"


def wait_back(names: Sequence[str]) -> str:
    """После перезапуска сервера ход ждёт переподключения шлюзов; `names` — готовый HTML имён."""
    if not names:
        return WAIT_BACK
    return f"{', '.join(names)} — ещё не на связи"


__all__ = ["LOST", "OUTSIDE", "QUEUE", "SERVER", "UPDATING", "WAIT_BACK", "WAIT_RELEASES", "gateway", "prior", "returned", "server",
           "wait_back", "wait_outside", "who"]
