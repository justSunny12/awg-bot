"""report.py — отчёт администратору: что перенесено, что нет и что сделать после. Только числа и имена, значений нет.

`counts` — та же потеря числами: по ним человек соглашается, и вторая сборка, на остановленной 4.2.x, сверяется с первой.
Чего там нет намеренно — счёта ключей и строк: бот между сборками работал, и они меняются сами.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Final, Iterable

from .admission.frame import name
from .catalog import Role
from .rules.keys import Fates
from .rules.keys import Fate as KeyFate
from .rules.settings import UNKNOWN, Settings
from .source.env import Env

_ENV: Final = re.compile(r"BOT_TOKEN|ADMIN_ID|GW_BOT_TOKEN(?:_\d+)?")
_MAIN: Final = (("clients", "профилей"), ("devices", "устройств"), ("participants", "участников"), ("claims", "кодов приглашений"),
                ("routing_grant", "профилей с РФ-доступом"), ("gateways", "шлюзов"))
_KEYS: Final[tuple[tuple[KeyFate, str], ...]] = (
    ("left", "5.0.0 не нужны"), ("legacy", "следы выпусков до 4.2.0"), ("slotless", "о шлюзах, которых уже нет"),
    ("other", "другой роли установки"), ("unread", "не разобраны, 5.0.0 соберёт заново"))

DNS_OFF: Final = "  общая служба dnsmasq выключается: ставил её не шлюз, но и своих настроек в ней нет"


@dataclass
class Report:
    role: Role
    at: str
    settings: Settings
    env: Env
    strangers: tuple[str, ...]
    laid: Counter[str] = field(default_factory=Counter)
    keys: Fates = field(default_factory=Fates)
    admin_had_profile: bool = True
    same_code: int = 0
    slots: tuple[tuple[int, str], ...] = ()
    hand: tuple[tuple[str, tuple[str, ...]], ...] = ()   # файл интерфейса и строки, дописанные в нём человеком
    peers: int = 0                                       # пиров, которых нет в базе
    dns_off: bool = False                                # выключается служба dnsmasq, которую ставила не 4.2.0
    service: int = 0                                     # служебные профили: человек их не видит, в счёт не идут

    def _leaves(self, *fates: str) -> list[str]:
        return [leaf for leaf, fate in self.settings.fates.items() if fate in fates]

    def counts(self) -> str:
        found = {"same_code": self.same_code, "settings_changed": len(self._leaves("changed")),
                 "settings_unknown": len(self._leaves("unknown")), "ssh_closed": int(self.settings.closed),
                 "hand_lines": sum(len(lines) for _path, lines in self.hand),
                 **({"dns_off": 1} if self.dns_off else {}), **{f"slot_{n}": 1 for n, _label in self.slots}}
        return "".join(f"{key}={n}\n" for key, n in found.items())

    def text(self) -> str:
        out = [f"Перенос с 4.2.0 на 5.0.0 — {self.at}", "", "Перенесено"]
        if self.role == "server":
            out += [f"  {word}: {self.laid[table] - (self.service if table == 'clients' else 0)}" for table, word in _MAIN]
        out += [f"  ключей состояния: {self.keys.count('moved')}",
                f"  настроек: {len(self._leaves('moved', 'changed'))}", "  строк по таблицам:"]
        out += [f"    {table} {n}" for table, n in sorted(self.laid.items()) if n]
        out += ["", "Не перенесено"]
        out += [f"  ключи состояния, {word}: {self.keys.count(fate)}" for fate, word in _KEYS if self.keys.count(fate)]
        out += _named("следы выпусков до 4.2.0", self.keys.by.get("legacy", {}))
        out += [f"  настройки, 5.0.0 не нужные: {len(self._leaves('left', 'host', 'other'))}"]
        if self.same_code:
            out.append(f"  коды приглашений, совпавшие с другими: {self.same_code} — выпустите их заново")
        out += _named(f"незнакомые настройки (сохранены в {UNKNOWN})", self._leaves("unknown"))
        out += _named("незнакомые строки окружения", (n for n in self.env.names if not _ENV.fullmatch(n)))
        if self.env.odd:
            out.append(f"  строки окружения не по форме, номера: {', '.join(map(str, self.env.odd))}")
        bots = sum(n.startswith("GW_BOT_TOKEN") for n in self.env.names)
        if bots:
            out.append(f"  токены ботов шлюзов: {bots} — в 5.0.0 у шлюзов нет своих ботов")
        out += _named("незнакомые файлы", self.strangers)
        out += self._told()
        return "\n".join(out) + "\n"

    def _told(self) -> list[str]:
        """Изменённое и то, что человеку надо знать или сделать."""
        out = ["", "Обратите внимание"]
        out += _named("настройки изменены (адреса IPv6 убраны; проверка обновлений «никогда» — раз в месяц без уведомлений; пустые — по умолчанию)",
                      self._leaves("changed"))
        if self.settings.closed:
            out.append("  среди адресов, которым открыт вход по SSH, были только IPv6: список пуст, и после переноса "
                       "вход открыт любому адресу IPv4")
        out += [f"  из {path} уйдут строки: {', '.join(lines)} — сделанное ими живёт до перезагрузки" for path, lines in self.hand]
        if self.peers:
            out.append(f"  пиров AWG, которых нет в базе: {self.peers} — встанут в «Устройства без пользователя» с общим ключом сервера; "
                       "если у пира свой PresharedKey, связь с ним пропадёт")
        if self.dns_off:
            out.append(DNS_OFF)
        if self.role == "gateway":
            return [*out, "  шлюзом теперь управляют из бота сервера и из терминала; прежний бот шлюза больше не отвечает — чат с ним можно удалить"]
        if not self.admin_had_profile:
            out.append("  своего профиля у администратора не было — заведена только его учётная запись")
        if self.slots:
            out.append("  на каждом шлюзе запустите тот же установщик. Пока с перенесённым шлюзом нет связи, российские сервисы "
                       "могут видеть зарубежный адрес и отказывать в доступе")
            out += [f"    шлюз {n}{f' ({name(label)})' if label else ''}" for n, label in self.slots]
        return [*out, "  кнопки в старых сообщениях бота могут не сработать"]


def _named(what: str, names: Iterable[str]) -> list[str]:
    found = sorted(map(name, names))
    return [f"  {what}: {', '.join(found)}"] if found else []
