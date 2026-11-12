"""quorum_why.py — часть пакета reserve (см. __init__): запрос аварийного кода
словами по кодам. Текст запроса ветвится по причине нехватки голосов —
кворум отключён (`off`), голосует только этот сервер (`alone`), голосов мало
(`short`), — а у отключённого кворума есть своя причина (`off_code`): поле
события несёт коды, слова по ним — здесь. Прежние функции (`quorum`, причина
словами у окна кода) берут слова отсюда; отдельный модуль — чтобы `quorum`
и шаблоны событий брали одно и то же без встречного импорта."""
from __future__ import annotations

from datetime import tzinfo
from typing import Iterable

from awgbot.render.units import plural_ru

from .fmt import _e, _n, _when

OFF_PLAIN = "кворум отключён"          # причина без кода (codewin.rn_off_why): в скобках не повторяется

# коды причины отключённого кворума, которые называются как есть; прочие — по приставке «код:…»
_OFF_SAME = ("no_gateways", "not_acked", "blind", "keys")
_OFF_PREFIX = (("timing:", "timing"), ("overlap:", "overlap"), ("slot:", "slot"))
OFF_OTHER = "other"                    # ни один код не узнан — «кворум отключён» без скобок
_OFF_WORDS = {
    "no_gateways": "нет шлюзов с агентом v4.2.0 или новее",
    "not_acked": "состав кворума не подтверждён",
    "keys": "ключи кворума ещё не синхронизированы",
    "timing": "конфигурация параметров резервирования не синхронизирована",
    "overlap": "подсеть адресов зондов конфликтует с локальной сетью",
    "slot": "номер слота шлюза больше допустимого",
}


def off_code(codes: Iterable[object] | None) -> str:
    """Код причины «голосование не включено» — по первому узнанному коду линии; ни одного —
    `OFF_OTHER`."""
    for c in codes or []:
        if c in _OFF_SAME:
            return str(c)
        for prefix, code in _OFF_PREFIX:
            if str(c).startswith(prefix):
                return code
    return OFF_OTHER


def off_words(code: str, primary: str = "") -> str:
    """Причина словами. primary — имя основы, когда адресат — администратор резерва: свой зонд
    он видит так же, как в карточке; пусто — администратору основы. Пустой код — причины нет
    (кворум не отключали, голосующих просто нет)."""
    if not code:
        return ""
    if code == "blind":
        return f"локальный зонд проверки «{primary}» недоступен" if primary else "зонд резерва к серверу не работает"
    return _OFF_WORDS.get(code, OFF_PLAIN)


def _off_paren(off_why: str) -> str:
    why = off_why or "нет активных участников кворума"
    return "" if why == OFF_PLAIN else f" ({_e(why)})"


def need_reason(off_why: str, v: int) -> str:
    """Код причины по прежним входам: причина отключения названа или голосующих нет — `off`;
    голосует один — `alone`; иначе — `short`."""
    if off_why or not v:
        return "off"
    return "alone" if int(v) < 2 else "short"


def need_reserve(reason: str, primary: str, since: str, n: int, v: int, t: int, admin_opened: bool,
                 off_why: str = "", same_admin: bool = False, *, tz: tzinfo) -> str:
    """Т-К21 (администратору резерва) по коду причины: `off` — Т-К21д, `alone` — Т-К21г, прочее —
    голосов не хватает. `same_admin` — оба сервера ведёт один аккаунт: код у читающего, кнопка
    ввода — под этим же сообщением."""
    tail = ("нужен аварийный код администратора " + _n(primary)
            + (" — уже отправил ему запрос" if admin_opened else ", но он ещё не запускал этого бота, написать ему не могу"))
    if same_admin:
        tail = "нужен аварийный код " + _n(primary) + " — введи его кнопкой ниже"
    if reason == "off":
        return (f"⚠️ {_n(primary)} недоступен с {_when(since, tz=tz)}, а кворум отключён{_off_paren(off_why)} — принять "
                f"пользователей автоматически не смогу: {tail}")
    if reason == "alone":
        return (f"⚠️ {_n(primary)} не отвечает с {_when(since, tz=tz)}, а в кворуме участвует только этот сервер: шлюзов с "
                f"агентом v4.2.0+ нет — автоматический переезд недоступен, {tail}")
    return (f"⚠️ {_n(primary)} не отвечает с {_when(since, tz=tz)}, а голосов для переезда не хватает: сбой фиксируют {int(n)} из "
            f"{int(v)} {plural_ru(int(v), 'узла', 'узлов', 'узлов')} (требуется {int(t)}) — принять пользователей "
            f"автоматически не смогу: {tail}\n"
            "Если большинство зафиксирует недоступность, переезд произойдёт автоматически")


def need_primary(reason: str, primary: str, reserve: str, since: str, n: int, v: int, t: int, off_why: str = "", *,
                 tz: tzinfo) -> str:
    """Т-К21 (администратору основы в чат его роли в боте резерва) по коду причины."""
    if reason == "off":
        return (f"🆘 {_n(reserve)} не видит {_n(primary)} с {_when(since, tz=tz)}, а автоматический кворум "
                f"отключён{_off_paren(off_why)}\n"
                "Если сервер действительно упал — пришли сюда аварийный код")
    if reason == "alone":
        return (f"🆘 {_n(reserve)} не видит {_n(primary)} с {_when(since, tz=tz)}, а в кворуме остался только сервер резерва: "
                "шлюзов с агентом v4.2.0+ нет — автоматический переезд недоступен\n"
                "Если сервер действительно упал — пришли сюда аварийный код")
    return (f"🆘 {_n(reserve)} не видит {_n(primary)} с {_when(since, tz=tz)}, а голосов для переезда не хватает: сбой фиксируют "
            f"{int(n)} из {int(v)} {plural_ru(int(v), 'узла', 'узлов', 'узлов')} (требуется {int(t)})\n"
            "Если сервер действительно упал — пришли сюда аварийный код; если большинство зафиксирует недоступность, "
            "переезд произойдёт автоматически")
