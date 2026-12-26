"""access.py — слова «🛡 SSH-доступ» шлюза: откуда вход открыт всегда (туннель, локальная сеть, другие шлюзы), фильтр
снаружи, что не так с sshd и его конфигом, ввод порта и адресов. Слова фильтра, списка и порта, общие с сервером (отказы,
«не узнать»), — в `render/settings/fw.py`: одна причина говорится одинаково на обоих экранах.

Шлюз отличается от сервера правдой о пустом списке: локальная сеть, сервер AWG и подсети других шлюзов открыты всегда,
поэтому включённый фильтр без адресов не открывает вход всем, а оставляет снаружи только сервер AWG. Отказы — простым
текстом: экранирует их показ."""
from __future__ import annotations

from typing import Final

from awgbot.render.gateways.terms import NO_LINK
from awgbot.render.settings.terms import code
from awgbot.render.textfmt import rich

PORT: Final = "Порт"
TUNNEL: Final = "Из туннеля"
LAN: Final = "Из локальной сети"
PEERS: Final = "От других шлюзов"
OUTSIDE: Final = "🌐 Снаружи"
ADD: Final = "➕ Адрес"
TURN_ON: Final = "включить"
TURN_OFF: Final = "выключить"
OPEN: Final = "открыт"
PEERS_LATER: Final = "откроется, когда подсети свяжутся"
NETS_UNKNOWN: Final = "подсети не узнать"
SSHD_DOWN: Final = "🔴 sshd не запущен"
OWNED: Final = {"omv": "OMV", "generator": "другой процесс"}
LETS_ALL: Final = "фильтр выкл — открыт всем"
LETS_ONLY: Final = "🟢 фильтр вкл — только адреса ниже"
LETS_SERVER: Final = "🔴 фильтр вкл, адресов нет — только сервер AWG"
LETS_LATER: Final = "фильтр появится после «🚑 Восстановить»"
NOTE: Final = ("Снаружи — это через проброс порта на роутере. Текущие сеансы при смене порта и фильтра не рвутся: проверь "
               "вход новым подключением. Роутер подменяет адрес при пробросе — фильтр по адресам не сработает")
OFFLINE: Final = f"⚠️ {NO_LINK[:1].upper()}{NO_LINK[1:]}"

# ── исходы и отказы ──────────────────────────────────────────────────────────
TURNED_ON: Final = "Фильтр включён — проверь вход новым подключением"
TURNED_OFF: Final = "Фильтр выключен: снаружи вход открыт всем"
ALL_THERE: Final = "Всё это уже в списке — пришли другие адреса"
NOT_ADDED_TITLE: Final = "Не добавлено в фильтр"

# ── ввод ─────────────────────────────────────────────────────────────────────
PORT_HINT: Final = "Пришли номер порта 1–65535. Текущие сеансы не рвутся — потом проверь вход новым подключением"
ADD_ASK: Final = (rich.para("➕ <b>Адреса для SSH-доступа</b>"),
                  rich.para("Пришли IP, подсеть или доменное имя через пробел, запятую или с новой строки. IPv6 не "
                            "подойдёт — список принимает только IPv4; адрес по имени буду обновлять сам"))


def tunnel(count: int | None) -> str:
    """Кому открыт вход из туннеля; `None` — сколько устройств, не узнать."""
    return f"{OPEN}: твои устройства" + (f" ({count})" if count is not None else "") + " и сервер AWG"


def nets(shown: list[str], more: str) -> str:
    """Подсети строки: названные — кодом, прочее — `more` (слово-дверь в список)."""
    return " · ".join([OPEN, ", ".join(code(n) for n in shown)] if shown else [OPEN]) + (f" {more}" if more else "")


def peers(shown: list[str], more: str) -> str:
    return nets(shown, more) if shown else PEERS_LATER


def rest(n: int) -> str:
    """Подпись двери в список подсетей, не вставших в строку."""
    return f"и ещё {n}"


def port_down(table: int) -> str:
    return f"{SSHD_DOWN} · {table}"


def port_owned(table: int, kind: str) -> str:
    """Порт, конфигом sshd которого ведёт не бот: менять его здесь нечем."""
    return f"{table} · ведёт {OWNED.get(kind, OWNED['generator'])}"


def lets(plumbing: str | None, on: bool, some: bool) -> str:
    """Кого фильтр пускает снаружи; `plumbing` — вид обвязки (`None` — не узнать: судит положение фильтра)."""
    if plumbing in ("old", "none"):
        return LETS_LATER
    if not on:
        return LETS_ALL
    return LETS_ONLY if some else LETS_SERVER


def omv_port(owner: int, table: int) -> str:
    return rich.para(f"⚠️ В OMV задан порт {owner}, sshd слушает {table} — нажми «Применить» в OMV")


def conf_port(effective: int, table: int) -> str:
    return rich.para(f"⚠️ В конфиге sshd порт {effective}, сервис слушает {table} — перезапусти sshd")


def extra(ports: list[int], table: int) -> str:
    said = ", ".join(str(p) for p in ports)
    what = "порт" if len(ports) == 1 else "порты"
    return rich.para(f"⚠️ sshd слушает ещё {what} ({said}) — фильтр держит только {table}")


def omv_rules(count: int) -> str:
    return rich.para(f"⚠️ В OMV свои правила файервола ({count}): работают вместе с фильтром, при смене порта поправь и их")


def covered(entry: str, net: str) -> str:
    """Строка не принятого: запись уже входит в сеть списка (HTML)."""
    return f"{code(entry)} — уже входит в {code(net)}"


def ask_port(table: int, lan_addr: str | None) -> tuple[str, ...]:
    """Приглашение порта; `lan_addr` — адрес шлюза в локальной сети (`None` — не узнать: без него)."""
    to = f"{code(lan_addr)}, новый порт" if lan_addr else "шлюз, новый порт"
    return (rich.para(f"🅿️ <b>Порт SSH</b> · сейчас {code(table)}"), rich.para(PORT_HINT),
            rich.para(f"Проброс на роутере, если он есть, поправь сам: снаружи любой порт → {to}"))


__all__ = ["ADD", "ADD_ASK", "ALL_THERE", "LAN", "LETS_ALL", "LETS_LATER", "LETS_ONLY", "LETS_SERVER", "NETS_UNKNOWN",
           "NOTE", "NOT_ADDED_TITLE", "OFFLINE", "OPEN", "OUTSIDE", "OWNED", "PEERS", "PEERS_LATER", "PORT", "PORT_HINT",
           "SSHD_DOWN", "TUNNEL", "TURNED_OFF", "TURNED_ON", "TURN_OFF", "TURN_ON", "ask_port", "conf_port", "covered",
           "extra", "lets", "nets", "omv_port", "omv_rules", "peers", "port_down", "port_owned", "rest", "tunnel"]
