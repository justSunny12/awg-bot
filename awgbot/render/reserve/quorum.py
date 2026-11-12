"""quorum.py — часть пакета reserve (см. __init__): кворум резерва — нехватка
голосов и приём аварийного кода (Т-К21, Т-РН3), голосование включено, без
кворума и кворум вернулся (Т-К7, Т-К8, Т-К12), ничья и её итог (Т-К5…Т-К6).
Правила — как у пакета; имена узлов кворума без двойных кавычек; пояс показа —
аргументом `tz`."""
from __future__ import annotations

import html
from datetime import tzinfo
from typing import Any, Iterable

from awgbot.render.units import plural_ru

from .fmt import _e, _n, _when


# ── нехватка голосов и аварийный код (этап 5) ───────────────────────────────

OFF_PLAIN = "кворум отключён"          # причина без кода (codewin.rn_off_why): в скобках не повторяется


def _off_paren(off_why: str) -> str:
    why = off_why or "нет активных участников кворума"
    return "" if why == OFF_PLAIN else f" ({_e(why)})"


def quorum_code_needed_reserve(primary: str, since: str, n: int, v: int, t: int, admin_opened: bool, off_why: str = "",
                               same_admin: bool = False, *, tz: tzinfo) -> str:
    """Т-К21 (Т-РУ7 под кворумом, админу резерва): голосов для переезда не хватает — приём кода
    открыт; Т-К21г — голосует только этот сервер (v = 1); Т-К21д — голосование о сервере не
    включено (причина), сигнал по линку пары. `same_admin` — оба сервера ведёт один аккаунт: код
    у читающего, кнопка ввода — под этим же сообщением."""
    tail = ("нужен аварийный код администратора " + _n(primary)
            + (" — уже отправил ему запрос" if admin_opened else ", но он ещё не запускал этого бота, написать ему не могу"))
    if same_admin:
        tail = "нужен аварийный код " + _n(primary) + " — введи его кнопкой ниже"
    if off_why or not v:
        return (f"⚠️ {_n(primary)} недоступен с {_when(since, tz=tz)}, а кворум отключён{_off_paren(off_why)} — принять "
                f"пользователей автоматически не смогу: {tail}")
    if int(v) < 2:
        return (f"⚠️ {_n(primary)} не отвечает с {_when(since, tz=tz)}, а в кворуме участвует только этот сервер: шлюзов с "
                f"агентом v4.2.0+ нет — автоматический переезд недоступен, {tail}")
    return (f"⚠️ {_n(primary)} не отвечает с {_when(since, tz=tz)}, а голосов для переезда не хватает: сбой фиксируют {int(n)} из "
            f"{int(v)} {plural_ru(int(v), 'узла', 'узлов', 'узлов')} (требуется {int(t)}) — принять пользователей "
            f"автоматически не смогу: {tail}\n"
            "Если большинство зафиксирует недоступность, переезд произойдёт автоматически")


def quorum_code_needed_primary(primary: str, reserve: str, since: str, n: int, v: int, t: int, off_why: str = "", *,
                               tz: tzinfo) -> str:
    """Т-К21 (Т-РУ7б под кворумом, админу основы в чат его роли в боте резерва); Т-К21г — v = 1;
    Т-К21д — без кворума."""
    if off_why or not v:
        return (f"🆘 {_n(reserve)} не видит {_n(primary)} с {_when(since, tz=tz)}, а автоматический кворум "
                f"отключён{_off_paren(off_why)}\n"
                "Если сервер действительно упал — пришли сюда аварийный код")
    if int(v) < 2:
        return (f"🆘 {_n(reserve)} не видит {_n(primary)} с {_when(since, tz=tz)}, а в кворуме остался только сервер резерва: "
                "шлюзов с агентом v4.2.0+ нет — автоматический переезд недоступен\n"
                "Если сервер действительно упал — пришли сюда аварийный код")
    return (f"🆘 {_n(reserve)} не видит {_n(primary)} с {_when(since, tz=tz)}, а голосов для переезда не хватает: сбой фиксируют "
            f"{int(n)} из {int(v)} {plural_ru(int(v), 'узла', 'узлов', 'узлов')} (требуется {int(t)})\n"
            "Если сервер действительно упал — пришли сюда аварийный код; если большинство зафиксирует недоступность, "
            "переезд произойдёт автоматически")


def quorum_manual_dns(primary: str, reserve: str, since: str, n: int, v: int, linked: bool = True, *,
                      tz: tzinfo) -> str:
    """Админу резерва: большинство сказало «нет» о сервере, а открыть зону без его ключа нечем —
    DNS-запись у него «вручную» (конверта DNS в пакете нет): ни по голосам, ни по аварийному коду
    пользователи сюда не переедут. Остаётся переезд кнопкой в боте основы, если тот ещё отвечает —
    а кнопке нужен линк пары: без связи с основой (`linked` ложно) совет про неё не даётся."""
    at = _when(since, tz=tz)
    button = (f"Если бот {_n(primary)} отвечает — переведи пользователей кнопкой «🔀 Переезд на {_n(reserve)}» в его "
              "«🛟 Резерв»; если сервер упал — переезда не будет, пока он не вернётся." if linked else
              f"Переезд кнопкой «🔀 Переезд на {_n(reserve)}» в боте {_n(primary)} тоже недоступен, пока этот сервер с "
              "ним не на связи: переезда не будет, пока связь не вернётся.")
    return (f"⚠️ {_n(primary)} не отвечает" + (f" с {at}" if at else "") + f": сбой фиксируют {int(n)} из {int(v)} "
            f"{plural_ru(int(v), 'узла', 'узлов', 'узлов')} — перевести его пользователей сюда этот сервер не может\n"
            f"DNS-запись у {_n(primary)} настраивается вручную, а аварийный переезд (по голосам и по аварийному коду) "
            "меняет её сам.\n"
            f"{button} Чтобы пользователи переезжали "
            f"сами, на {_n(primary)} в «🛟 Резерв» → «🌐 DNS-запись» выбери провайдера с API и задай токен")


def code_window_closed(primary: str, why: str, reserve: str = "") -> str:
    """Т-РН3 (админу основы): приём кода закрыт — большинство снова видит сервер (quorum), голосов
    хватило (taken), второй сервер снова видит его (seen, v = 1) или снова на связи по линку пары (link)."""
    if why == "taken":
        return "ℹ️ Голосов хватило — переезд идёт сам, код не нужен"
    if why == "link":
        return f"ℹ️ {_n(reserve) if reserve else 'Резерв'} снова на связи с {_n(primary)} — переезд не нужен"
    if why == "seen":
        return f"ℹ️ {_n(reserve) if reserve else 'Резерв'} снова видит {_n(primary)} — переезд не нужен"
    return f"ℹ️ Большинство снова видит {_n(primary)} — переезд не нужен"


def code_wrong(left: int) -> str:
    """Т-РН3: код не подошёл."""
    return f"⚠️ Код не подошёл. Осталось попыток: {int(left)}" + (" — следующие через час" if left else "")


def code_open_failed(primary: str, reason: str) -> str:
    return f"⚠️ Код подошёл, но пользователей {_n(primary)} поднять не удалось: {_e(reason)}. Приём кода снова открыт"


# ── кворум (4.2.0) ──────────────────────────────────────────────────────────

def _names(names: Iterable[str] | None) -> str:
    return ", ".join(_n(x) for x in names or [])


def quorum_enabled(reserve: str, gateways: list[str], me: str = "") -> str:
    """Т-К12 (админу основы, без звука): голосование включено; ключ и код прежние."""
    who = _n(reserve) + (" и шлюзы " + _names(gateways) if gateways else "")
    whose = f"пользователей {_n(me)}" if me else "пользователей"
    return f"🗳 Голосование включено: о переезде {whose} решает большинство — {who}"


def quorum_fenced(name: str, y: int, v: int, since: str, *, tz: tzinfo) -> str:
    """Т-К7 (админу лидера, без звука): без кворума."""
    return (f"⚠️ {_n(name)} без кворума с {_when(since, tz=tz)}: видят {int(y)} из {int(v)} — бот не обрабатывает запросы "
            "пользователей, VPN работает. Пройдёт само, когда голоса вернутся")


def quorum_unfenced(name: str, y: int, v: int) -> str:
    """Т-К8 (тому же, без звука): кворум вернулся."""
    return f"✅ Кворум вернулся: {_n(name)} видят {int(y)} из {int(v)} — бот снова отвечает пользователям"


def quorum_enabled_peer(primary: str) -> str:
    """Т-К12б (админу второго сервера, без звука)."""
    return f"🗳 Голосование о {_n(primary)} включено: этот сервер и шлюзы {_n(primary)} решают, когда его пользователям переезжать сюда"


def _qn(name: str) -> str:
    """Имя узла кворума: чужой шлюз приходит уже с кавычками («шлюз 3 «Beta»») — не удваивать."""
    return html.escape(name) if "«" in name else _n(name)


def _qnames(names: Iterable[str] | None) -> str:
    return ", ".join(_qn(x) for x in names or [])


def _tie_head(name: str, since: str, see: list[str], no: list[str], *, tz: tzinfo) -> list[str]:
    return [f"🚨 Ничья о сервере {_n(name)} с {_when(since, tz=tz)}: половина голосующих его видит, половина — нет",
            "Видят: " + (_qnames(see) or "никто"), "Не видят: " + (_qnames(no) or "никто")]


def _tie_info(name: str, info: dict[str, Any] | None, said: str = "", *, tz: tzinfo) -> str:
    if not info:
        return f"Справки о трафике {_n(name)} нет: видящие не на связи с этим сервером"
    hs = int(info.get("hs") or 0)
    flow = "трафик идёт" if info.get("flow") else "трафика нет"
    tail = f" (со слов {_qn(said)}, {_when(str(info.get('at') or ''), tz=tz)})" if said else ""
    return f"На {_n(name)}: на связи {hs} {plural_ru(hs, 'устройство', 'устройства', 'устройств')}, {flow}{tail}"


def quorum_tie_leader(name: str, reserve: str, since: str, see: list[str], no: list[str], info: dict[str, Any] | None, *,
                      tz: tzinfo) -> str:
    """Т-К5 (админу лидера, со звуком): ничья о моём сервере — поимённо, справка своя."""
    return "\n".join(_tie_head(name, since, see, no, tz=tz) + [_tie_info(name, info, tz=tz),
                      f"Сам бот пользователей не переведёт: проверь, доходит ли VPN до пользователей, и, если нет, — "
                      f"«🔀 Переезд на {_n(reserve)}»"])


def quorum_tie_candidate(name: str, since: str, see: list[str], no: list[str], info: dict[str, Any] | None, said: str,
                         told_peer: bool, *, tz: tzinfo) -> str:
    """Т-К5б (админу кандидата, со звуком)."""
    last = (f"Пользователи {_n(name)} сами сюда не переедут — решает администратор {_n(name)}, бот написал ему" if told_peer
            else f"Пользователи {_n(name)} сами сюда не переедут — решает администратор {_n(name)}, его администратор этот бот ещё не открывал — "
                 "написать ему некуда")
    return "\n".join(_tie_head(name, since, see, no, tz=tz) + [_tie_info(name, info, said, tz=tz), last])


def quorum_tie_peer(name: str, since: str, see: list[str], no: list[str], info: dict[str, Any] | None, said: str, *,
                    tz: tzinfo) -> str:
    """Т-К5в (админу спорного сервера в его роли, со звуком, кнопка peer_code)."""
    return "\n".join([f"🚨 Ничья о твоём сервере {_n(name)} с {_when(since, tz=tz)}",
                       "Видят: " + (_qnames(see) or "никто"), "Не видят: " + (_qnames(no) or "никто"), _tie_info(name, info, said, tz=tz),
                       f"Если {_n(name)} не доходит до пользователей, а в её бот не попасть, — пришли аварийный код"])


def quorum_tie_over(name: str, y: int, v: int, outcome: str, *, mine: bool = False) -> str:
    """Т-К6 (тем же адресатам, со звуком): чем кончилось — stayed | moved | fenced."""
    tail = {"moved": f"пользователи переехали{'' if mine else ' сюда'}",
            "fenced": f"{_n(name)} без кворума, бот не обрабатывает запросы"}.get(outcome, f"пользователи остались на {_n(name)}")
    return f"✅ Ничьей о {_n(name)} больше нет: видят {int(y)} из {int(v)} — {tail}"
