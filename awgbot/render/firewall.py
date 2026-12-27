"""firewall.py — тексты событий файервола: порт sshd ушёл с порта фильтра, фильтр
открыт всем.

Слова те же, что у прежних функций текста (`domain/notices/firewall`) и строк
на месте выпуска (`domain/services/sshaccess`, `domain/gwssh`): там они теперь
берутся отсюда.
"""
from __future__ import annotations

import html
from typing import Final, Mapping

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import items, num, os_line, text

NAMES_SHOWN = 5                    # имён в «фильтр открыт всем»; дальше — «[+N]»

# ── порт sshd и фильтр, открытый всем ────────────────────────────────────────

def server_port_followed(conf: object, listening: object, owner: str) -> str:
    """Сервер: порт sshd сменила другая программа — фильтр перешёл на него."""
    who = "OMV" if owner == "omv" else "другая программа"
    return (f"🛡 Порт SSH на сервере изменился: <code>{conf}</code> → <code>{listening}</code> "
            f"({'задал' if owner == 'omv' else 'задала'} {who}). Фильтр переведён на новый порт. Если снаружи стоит "
            "файервол провайдера — открой в нём новый порт")


def server_port_changed(old: object, new: object) -> str:
    return (f"✅ Порт SSH: {old} → {new}. Текущие сеансы не рвутся — проверь вход новым "
            f"подключением на порт {new}; файервол провайдера, ufw или fail2ban — открой порт и там")


# чем кончилось задание смены порта (`agent.sshaccess.model.PutHow`, полноту сверяет тест)
PORT_WHY: Final[Mapping[str, str]] = {
    "read": "конфиг sshd не прочитан", "listen": "не узнать, что слушает sshd", "write": "конфиг sshd не записан",
    "check": "sshd не принял конфиг с новым портом", "effective": "новый порт в конфиге не действует",
    "restart": "sshd не перезапустился", "silent": "sshd не слушает новый порт", "slow": "смена не уложилась в срок",
    "program": "программа хоста не выполнилась", "interrupted": "смена прервана",
    "down": "смена прервана, и sshd не слушает ни один порт — новых входов нет, перезапусти его с консоли",
}


def server_port_unchanged(reason: str) -> str:
    said = PORT_WHY.get(reason, "")
    return f"⚠️ Порт не изменён: {said}" if said else "⚠️ Порт не изменён"


def server_port_locked(listening: object, conf: object) -> str:
    return (f"⚠️ <code>sshd</code> слушает порт <code>{listening}</code>, а фильтр держит "
            f"<code>{conf}</code> — вход снаружи закрыт, из туннеля — устройствам администратора — открыт. "
            f"⚙️ Настройки → 🛡 SSH-доступ → «🅿️ Порт»: укажи <code>{listening}</code> — или верни <code>sshd</code> на "
            f"<code>{conf}</code>")


def open_to_all(bad: list[str]) -> str:
    names = ", ".join(f"<code>{html.escape(n)}</code>" for n in bad[:NAMES_SHOWN]) + (
        f" [+{len(bad) - NAMES_SHOWN}]" if len(bad) > NAMES_SHOWN else "")
    return (f"⚠️ Фильтр снаружи: доменные имена из списка адресов не резолвятся ({names}), сохранённых "
            "IP-адресов нет.\nSSH-доступ временно открыт для любых адресов (вход только по ключам). "
            "Проверь DNS сервера или добавь адрес: ⚙️ Настройки → 🛡 SSH-доступ → «➕ Адрес»")


# кто владеет конфигом sshd на шлюзе (`OwnerKind`): у конфига без владельца порт сменили правкой мимо бота,
# у чужого — его программа; владелец не назван или незнаком — никого
GW_WHO: dict[str, str] = {
    "none": " — <code>sshd_config</code> правили мимо бота",
    "omv": " (задал OMV)",
    "generator": " (задала другая программа)",
}


def gateway_port_changed(old: object, new: object, lan_addr: str = "") -> str:
    """Шлюз: смена порта удалась. `lan_addr` — адрес шлюза в локальной сети: его человек вписывает в проброс на
    роутере; неизвестен — «шлюз:порт»."""
    target = f"<code>{html.escape(lan_addr)}:{new}</code>" if lan_addr else f"шлюз:{new}"
    return (f"✅ Порт SSH: {old} → {new}. Текущие сеансы не рвутся — проверь вход новым подключением "
            f"на порт {new}; проброс порта на роутере (при наличии) поправь сам: снаружи &lt;любой порт&gt; → {target}")


def gateway_who(owner: object) -> str:
    return GW_WHO.get(str(owner), "") if owner is not None else ""


def gateway_port_followed(cur: object, port: object, who: str, ok: bool) -> str:
    """Шлюз: порт sshd сменился; `who` — gateway_who, `ok` — таблица перевыставлена."""
    tail = ("Фильтр переведён на новый порт: из туннеля, из локальной сети "
            "и снаружи" if ok else
            "Таблицу перевыставить не удалось — повторю через несколько минут; "
            "пока сервер по линку стучится в старый порт")
    return f"🛡 Порт SSH на шлюзе изменился: <code>{cur}</code> → <code>{port}</code>{who}. {tail}"


# ── шаблоны ──────────────────────────────────────────────────────────────────

@template(ev.evt_firewall_ssh_port_change, variants=["done"])
def _port_changed(s: Shown) -> str:
    return server_port_changed(num(s, "before"), num(s, "after"))


@template(ev.evt_firewall_ssh_port_change, variants=["failed"])
def _port_unchanged(s: Shown) -> str:
    line = os_line(s)
    return server_port_unchanged(text(s, "reason")) + (f"\n{line}" if line else "")


@template(ev.evt_firewall_ssh_port_followed, variants=["server"])
def _port_followed_server(s: Shown) -> str:
    return server_port_followed(num(s, "before"), num(s, "after"), text(s, "owner"))


@template(ev.evt_gateway_ssh_port_change, variants=["done"])
def _port_changed_gateway(s: Shown) -> str:
    return gateway_port_changed(num(s, "before"), num(s, "after"), text(s, "lan_addr"))


@template(ev.evt_gateway_ssh_port_change, variants=["failed"])
def _port_unchanged_gateway(s: Shown) -> str:
    line = os_line(s)
    return server_port_unchanged(text(s, "reason")) + (f"\n{line}" if line else "")


@template(ev.evt_gateway_ssh_port_followed, variants=["followed"])
def _port_followed_gateway(s: Shown) -> str:
    return gateway_port_followed(num(s, "before"), num(s, "after"), gateway_who(s.get("owner")), True)


@template(ev.evt_gateway_ssh_port_followed, variants=["reassert_failed"])
def _port_followed_failed(s: Shown) -> str:
    return gateway_port_followed(num(s, "before"), num(s, "after"), gateway_who(s.get("owner")), False)


@template(ev.evt_firewall_ssh_port_locked)
def _port_locked(s: Shown) -> str:
    return server_port_locked(num(s, "listening"), num(s, "conf"))


@template(ev.evt_firewall_ssh_open_to_all)
def _open_to_all(s: Shown) -> str:
    return open_to_all([str(n) for n in items(s, "names")])
