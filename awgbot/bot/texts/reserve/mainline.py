"""mainline.py — строка резерва на главной администратора (Т-Р17) словами по кодам `reserve.main_status`.

Агент называет строку фактами: кружком, ходом и моментом (`MainStatus`); слова — здесь, те же, что
прежде рисовал сам резерв: имя, кружок и короткая суть. 🟢 — переехать можно прямо сейчас или резерв
несёт пользователей; 🟡 — не готов (с причиной) или идёт ход переезда, возврата; 🔴 — линк пары молчит.
Момент без значения — «?», как у прежней строки.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.reserve.model import MainStatus
from awgbot.render import timeutil

DOTS: Final = {"ready": "🟢", "wait": "🟡", "down": "🔴"}


def _clock(iso: str) -> str:
    return timeutil.iso_clock(iso, "?")


def _day(iso: str) -> str:
    return timeutil.iso_dt(iso, "?")


def main_reason(why: str, name: str) -> str:
    """Причина неготовности для строки главной: имя резерва в строке уже есть, сторона — «у тебя»."""
    why = why.replace("здесь выключено", "у тебя выключено").replace(f"у «{name}» выключено", "выключено")
    why = why.replace(f"у «{name}»: ", "").replace("здесь: ", "у тебя: ")
    why = why.replace(f"у «{name}» v", "v").replace(", здесь v", ", у тебя v")          # версии: «v4.0.0, у тебя v4.1.0 — …»
    if why.startswith(f"«{name}» "):                      # «„Beta“ не читает формат…», «… не умеет принимать…»
        why = why[len(f"«{name}» "):]
    return why.replace("у резерва устарели", "устарели")


def _text(st: MainStatus) -> str:
    at = str(st.at or "")
    v = st.variant
    if v == "leaving":
        return "твои пользователи переезжают — жду смену DNS-записи"
    if v == "away":
        return f"несёт твоих пользователей и бот с {_clock(at)}"
    if v == "returning":
        return "твои пользователи возвращаются на сервер"
    if v == "relay_home":
        return f"твои пользователи возвращаются на сервер — пересылка до {_day(at)}"
    if v == "hosting":
        return f"чужие пользователи и бот у тебя с {_clock(at)}"
    if v == "relay_guest":
        return f"чужие пользователи возвращаются на резерв — пересылка до {_day(at)}"
    if v == "down":
        return f"недоступен с {_clock(at)}"
    if v == "offline":
        return "сейчас не на связи"
    if v == "never":
        return "связи ещё не было"
    if v == "not_ready":
        return f"не готов: {main_reason(st.why, st.peer)}"
    return f"резерв готов · данные от {_clock(at)}"


def main_status(st: MainStatus | None) -> dict[str, str]:
    """Строка для шапки главной: {name, dot, text}; пары нет — пусто."""
    if st is None:
        return {}
    return {"name": st.peer, "dot": DOTS[st.dot], "text": _text(st)}


def main_line(st: MainStatus | None) -> str:
    """Та же строка одним текстом: «🛟 Beta 🟢 резерв готов · …»; пары нет — пусто."""
    s = main_status(st)
    return f"🛟 {s['name']} {s['dot']} {s['text']}" if s else ""


__all__ = ["DOTS", "main_line", "main_reason", "main_status"]
