"""api.py — свой договор gw.sshaccess: только то, чего нет в общих `sshaccess.api.Api` и `firewall.api.Inbound`.

Модуль — sshd шлюза и вход на него: порт как факт, таблица обвязки на этом порту, фильтр снаружи (IPv4 и IPv6) и
его адреса, туннельные адреса своего списка (к sshd из туннеля при любом положении фильтра — слияние с устройствами
администратора), адреса администратора сверх присланных; файл `firewall.env` (служба
хоста: `fw.gw_local`, `fw.gw_local_put`) и наборы с динамикой (`fw.gw_set_put`: `ssh_allow4`,
`tunnel_ssh4`, `server4`, `lan4`, `lan6`) — его. Рестарт юнита — через `gw.host.reassert`.

На проводе три договора: `gw.sshaccess` (этот), `sshaccess` и `firewall` (половина `Inbound`) — `gw/sshaccess/
build.py` отдаёт кортеж из трёх собранных (`roles.GATEWAY_ORDER` называет `sshaccess` и `firewall` сразу после
`gw.sshaccess`). Свой такт — только `gw.sshaccess.change`: смена порта (`sshaccess.port_change`) — долгая, вызов
принимает её и отвечает состоянием с `PortFact.change`, исход доводит такт; `follow` — шаг такта монитора до сбора
проверок (иначе снимок назвал бы «таблица не на порту» то, что ещё не пробовали). Выпускает
`evt_gateway_ssh_port_followed` (варианты `followed`, `reassert_failed`; раз на значение — `gw.sshaccess.port_told`)
и `evt_gateway_ssh_port_change` (исход принятой смены порта: `done`, `failed`).

Половина «вход» на шлюзе отказывает иначе, чем на сервере. Локальная сеть, сервер и подсети других шлюзов открыты
всегда — запереться нельзя, поэтому отказов `no_address` (включить фильтр с пустым списком) и `last_address`
(убрать последний адрес при включённом фильтре) нет, и `Resolved.open_to_all` всегда `False`. Фильтр включается и
выключается перевыставлением обвязки: не прошло — файл возвращается к прежнему положению и операция отказывает
(отказ общей формы службы хоста с операцией `link.gw_reassert`; обвязка занята — `busy` как есть); цепочки `ssh_in` нет —
включение отказывает до записи файла: таблица без неё — `failed{why: old_plumbing}`, таблицы нет — `failed{why:
no_plumbing}`; не уложилось в
срок — `failed{why: timeout, on}`, файл оставлен (юнит доработает с ним), а выключение не обещает «выключено
всегда» (`Off.applied` сервера): срок — отказ со значением `on: false`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.gw.host.model import Probe
from awgbot.agent.gw.model import Check
from awgbot.agent.gw.sshaccess.model import Always, Followed, Saved
from awgbot.proto.ops import act, read


class Api(Protocol):
    @read(time="script")
    @rule(ADMINS, via=ON_HOST)
    def always(self) -> Always:
        """Откуда SSH открыт всегда (локальная сеть — по обходу `gw.host` последнего такта; вид обвязки `plumbing` —
        по таблице, которую последний такт отдал `follow`; её нет в памяти — одно живое чтение
        `gw.host.table()`, запоминается до следующего такта). Служба хоста не ответила, подсети локальной сети
        последний такт не узнал (операция `route.link_routes`) или таблица не прочиталась и живьём (`fw.gw_table`) —
        отказ общей формы. Хост."""

    @read(time="script")
    @internal
    def saved(self) -> Saved:
        """Свои настройки для копии на сервере (зовёт `gw.keep`). Хост."""

    @act(time="script")
    @internal
    def saved_put(self, saved: Saved) -> bool:
        """Записать настройки из копии (проверка всех значений — до первой записи); перевыставление обвязки — за
        вызывающим. Ответ — менялось ли. Отказ: `invalid{field}`. Зовёт `gw.keep`. Хост."""

    @act(time="script")
    @internal
    def follow(self, probe: Probe) -> tuple[Followed | None, tuple[Check, ...]]:
        """Шаг такта монитора по обходу `gw.host` того же такта (`probe`): своих чтений строк юнита и пира линка нет.
        sshd слушает не тот порт, что в файле, — записать, перевыставить таблицу сразу
        (`gw.host.reassert("ssh_port")`), событие один раз на значение; наборы с динамикой — к желаемому: адреса
        имён (`ssh_allow4`, только IPv4), туннельные адреса списка (`tunnel_ssh4`: подсети туннеля —
        `probe.env.client_subnet` и /30 `probe.link.addr`; строки юнита не прочитаны — набор не трогается), сервер
        (`server4`: адрес `probe.peer`, запас — `probe.plumbing.link_host`), локальная сеть (`lan4` —
        `probe.plumbing.lan_nets`, `lan6` — `lan_nets6` и `fe80::/10`, `fc00::/7`; не определилась — набор не
        трогается); обвязка не установлена (`probe.plumbing.installed`) — ничего не пишется; наборов в обвязке нет
        (выставлена не целиком) — `gw.host.reassert("ssh_filter")`; фильтр по настройке выключен, а переход на
        `ssh_in` в таблице стоит, или включён, цепочка `ssh_in` есть, а перехода нет, —
        `gw.host.reassert("ssh_filter", throttled=True)`. Порт sshd не удалось узнать — ничего не пишется и не
        перевыставляется, ответ `(None, …)` с проверкой `ssh_port` `ok=None` (`unread`); sshd не запущен — проверка
        `ssh_port` выключена (`off`, `sshd_down`). Идёт смена порта — порт не пишется и не перевыставляется, проверка
        `ssh_port` — `ok=None` с `heal`, наборы — как обычно. Вид обвязки по `probe.table` модуль помнит до
        следующего такта: по нему `always().plumbing` и включение фильтра (таблицы нет — `none`; не прочитана — «не
        узнать»). Обращения к службе хоста и
        перевыставление — до своих записей (`port_seen` и событие — короткой транзакцией после). Ответ — что
        последовало и проверки группы `ssh`. Хост."""

    @act
    @internal
    def forget_static(self) -> None:
        """«Статус» (`gw.mon.refresh`): забыть то, что модуль помнит о редко меняемом, — владельца конфига sshd и
        число правил файервола OMV (`model.OWNER_CACHE_S`); следующее чтение — живьём. Мгновенная."""


_ALL: Final = frozenset({"always", "saved", "saved_put", "follow", "forget_static"})
SERVED: Final = {"gateway": _ALL}
