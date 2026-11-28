"""
tools/firewall.py — `awg-bot firewall …`: аварийные команды фильтра входа по SSH.

  status        фильтр входа, список, таблица на хосте
  off           снять фильтр: вход по SSH откроется со всех адресов

На шлюзе таблицы хоста нет — status без неё.

Включение фильтра, список адресов и прочие порты — в боте.
"""
from __future__ import annotations

# Команда ходит к модулю файервола агента по его сокету (`tools/agentcli.py`) от имени терминала: базу и
# настройки не открывает, таблицу не ставит, в Telegram не пишет. Всё, что команда печатает и на чём решает, — из
# ответов агента.

import contextlib
import sys
from dataclasses import dataclass
from typing import Any, Callable, Final, Iterator, Mapping, cast

from awgbot.agent.firewall import api as fw_api
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller, Result
from tools import agentcli
from tools.firewall_words import words

USAGE: Final = "usage: awg-bot firewall status | off"
GATEWAY: Final = "gateway"


def install_role() -> str:
    """Роль установки (`server`, `gateway`) из файла окружения службы хоста. Не узнать — пустая строка: команда
    ведёт себя как на сервере, как и слова отказа (`agentcli.where`)."""
    try:
        from awgbot.common import config
        return config.role()
    except Exception:                                    # noqa: BLE001 — роль не узнать, это не повод падать
        return ""


# ── связь с агентом ─────────────────────────────────────────────────────────

class _Named:
    """Вызывающая сторона, которая помнит последнюю операцию — её имя стоит в словах отказа."""

    def __init__(self, inner: Caller, link: "Link") -> None:
        self._inner = inner
        self._link = link

    @property
    def via(self) -> str:
        return self._inner.via

    def call(self, method: str, params: Mapping[str, Any] | None = None, **kw: Any) -> Result:
        self._link.op = method
        return self._inner.call(method, params, **kw)


class Link:
    """Связь команды с агентом. Соединение — при первом вызове. `op` — последняя позванная операция."""

    def __init__(self, caller: agentcli.Keyed | None = None, *,
                 connect: Callable[[], agentcli.Keyed] | None = None) -> None:
        self._caller = caller
        self._connect = connect if connect is not None else agentcli.connect
        self._api: fw_api.Api | None = None
        self._keyed: agentcli.Keyed | None = None
        self.op = "firewall"

    def fw(self) -> fw_api.Api:
        """Договор модуля файервола у агента. Агент не принимает команды — `Absent`."""
        if self._api is None:
            caller = self._caller if self._caller is not None else self._connect()
            self._keyed = caller
            self._api = cast(fw_api.Api, remote(cast("type[Any]", fw_api.Api), "firewall", _Named(caller, self),
                                                actor=lambda: agentcli.ACTOR))
        return self._api

    @property
    def keyed(self) -> agentcli.Keyed | None:
        """Связь с агентом, если соединение уже было (слова отказа спрашивают по ней, назначен ли администратор)."""
        return self._keyed

    @contextlib.contextmanager
    def impatient(self) -> Iterator[None]:
        """Вызовы внутри — без повтора после срока ответа (`Keyed.impatient`)."""
        keyed = self._keyed
        if keyed is None:
            yield
            return
        with keyed.impatient():
            yield

@dataclass(frozen=True)
class _Run:
    link: Link
    gateway: bool = False        # роль шлюза: таблицы хоста у его агента нет (`fw_api.SERVED`)


# ── слова ───────────────────────────────────────────────────────────────────

def _off_hung() -> str:
    """Выключение: служба приняла запрос и не ответила в срок — повторять бесполезно, человеку — что проверить."""
    return (f"служба {agentcli.SERVICE} приняла команду и не ответила в срок — снят ли фильтр, неизвестно. "
            f"Проверь: awg-bot firewall status; служба: systemctl status {agentcli.SERVICE}")


# ── команды ──────────────────────────────────────────────────────────────────

def _list_lines(fw: fw_api.Api, link: Link) -> None:
    """Что из списка не встаёт адресами. Чтение не удалось — «не узнать», остальное состояние печатается."""
    try:
        r = fw.resolved()
    except RemoteError as e:
        print(f"разбор списка    : не узнать — {words(e, link.op)}")
        return
    lost = [n for n in r.unresolved if n not in r.held]
    held = [n for n in r.unresolved if n in r.held]
    if lost:
        print(f"не разрешаются   : {', '.join(lost)} — в таблицу не попадут")
    if held:
        print(f"не разрешаются   : {', '.join(held)} — стоят прежними адресами")
    if r.open_to_all:
        print("вход снаружи     : со всех адресов — ни одна запись списка не встала адресом")


def _table_lines(fw: fw_api.Api, link: Link) -> None:
    """Таблица на хосте и что в ней не так. Служба хоста не ответила — «не узнать», а не «таблицы нет»."""
    try:
        tab = fw.table()
    except RemoteError as e:
        print(f"таблица на хосте : не узнать — {words(e, link.op)}")
        return
    print("таблица на хосте : " + ("нет" if not tab.present else "стоит" if tab.current else
                                   "стоит, но расходится с настройками — служба поставит должную сама"))
    if tab.present and not tab.in_file:
        print("файл загрузки    : не совпадает с принятой таблицей — после перезагрузки хоста встанет не она")
    if tab.present:
        # набора нет в ядре при стоящей таблице — расхождение, как и другой набор
        live = tab.admins_live or []
        other = "" if set(live) == set(tab.admins) else f"; в ядре другой набор — {', '.join(live) or '—'}"
        print(f"вход из туннеля  : устройства администратора — {', '.join(tab.admins) or '—'}{other}")
    print(f"порты AWG (udp)  : {', '.join(map(str, tab.udp_ports)) or _NO_PORTS}")


_NO_PORTS: Final = "не найдены ни в одном интерфейсе — входящий порт AWG не открыт, пользователи не подключатся"


def _status(_args: list[str], run: _Run) -> int:
    """Состояние фильтра входа. На шлюзе — без таблицы хоста: этой операции у его агента нет."""
    fw = run.link.fw()
    f = fw.filter()
    print(f"фильтр входа     : {'включён' if f.enabled else 'выключен — вход по SSH снаружи открыт со всех адресов'}")
    print(f"список входа     : {', '.join(f.allow) or '—'}")
    print(f"порт SSH         : {f.ssh_port}")
    _list_lines(fw, run.link)
    if not run.gateway:
        _table_lines(fw, run.link)
    ufw = fw.rivals().ufw
    print(f"ufw              : {'не узнать' if ufw is None else 'активен — второй владелец правил' if ufw else 'нет'}")
    return agentcli.RC_OK


def _off(_args: list[str], run: _Run) -> int:
    """Снять фильтр. Агент принял запрос и не ответил в срок — одна попытка, без повторов: исход неизвестен, и
    человеку сразу говорится, что проверить."""
    fw = run.link.fw()
    try:
        with run.link.impatient():
            off = fw.disable()
    except RemoteError as e:
        if e.name != "timeout":
            raise
        agentcli.say(_off_hung())
        return agentcli.RC_REFUSED
    print("  фильтр снят, выход пользователей в интернет (NAT) оставлен" if off.applied else
          "  таблица без фильтра ещё не встала — служба поставит её сама")
    print("Фильтр выключен — вход по SSH открыт со всех адресов (доступ не потерян).")
    print("Старые слои (ufw и т.п.) не возвращаются сами.")
    return agentcli.RC_OK


COMMANDS: Final[Mapping[str, Callable[[list[str], _Run], int]]] = {
    "status": _status, "off": _off,
}


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None, link: Link | None = None,
         role: Callable[[], str] | None = None) -> int:
    """`caller` или `link` — связь с агентом (тесты); не названы — сокет агента. `role` — роль хоста (тесты);
    не названа — роль установки."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    cmd = COMMANDS.get(args[0]) if args else None
    if cmd is None:
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    run = _Run(link if link is not None else Link(caller), (role or install_role)() == GATEWAY)
    try:
        return cmd(args[1:], run)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except RemoteError as e:
        agentcli.say(words(e, run.link.op, run.link.keyed))
        return agentcli.RC_REFUSED


if __name__ == "__main__":
    sys.exit(main())
