"""api.py — договор модуля sshaccess: порт входа на хосте.

Порядок смены порта: запись намерения, затем таблица открывает новый порт (`firewall.ssh_port_put`), затем sshd
(задание `host.sshd_port_put`); вызов отвечает сразу состоянием (`PortFact.change` — «идёт»). Исход доводит такт
`sshaccess.change` (`job.wait` до 400 с → `host.port_put_result`): sshd не принял — таблица возвращается; итог не
узнан — судит факт (где слушает sshd), а не узнать и факт — не трогается ничего. Исход — ровно одно событие
`evt_firewall_ssh_port_change` (`done`/`failed`), и после перезапуска агента. Срока отката нет намеренно.
Конфигом sshd владеет другая программа — менять отсюда нельзя: она вернёт порт при первой своей генерации; владельца
не узнать — не менять.

О sshd известно одно из трёх (`PortFact.sshd`): слушает — порты узнаны; не запущен; узнать не удалось — с отказом
службы хоста. «Не удалось узнать» не становится ни «не запущен», ни «расхождения нет»: пока порт не узнан, таблица
за sshd не следует, порт не меняется, отметки не снимаются. Этот же договор исполняет шлюз (`gw.sshaccess`).

Модуль объявляет ядру (`sshaccess/build.py` → `Built`): такт `sshaccess.drift` (период `monitor`): фильтр выключен —
предупреждать не о чем; sshd слушает не на порту таблицы: у конфига есть владелец — таблица следует за sshd
(`firewall.ssh_port_put`), нет — предупреждение; раз на значение (`sshaccess.drift_told`); sshd не запущен или порт
не узнать — ничего не пишется, отметка не снимается. Исполняет порт `firewall.Sshd` (`sshaccess/serves.py`, над
`host.sshd_listening`): порты, которые слушает sshd, — постоянному правилу входа из туннеля (оно стоит и при
выключенном фильтре, поэтому порт sshd вне порта таблицы из туннеля всем не открыт); не узнать — `None`.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, rule
from awgbot.agent.sshaccess.model import Busy, PortFact, SshdOwner
from awgbot.proto.ops import act, read
from awgbot.proto.types import Port


class Api(Protocol):
    @read
    @rule(ADMINS)
    def port(self) -> PortFact:
        """Порт в таблице и что известно о sshd (`host.sshd_listening`): слушает — порты; пустой ответ — не
        запущен; отказ или молчание службы хоста — `sshd = "unknown"` с отказом в `why` (не отказ операции:
        порт таблицы известен всегда)."""

    @read(time="apply")
    @rule(ADMINS)
    def owner(self) -> SshdOwner:
        """Кто владеет конфигом sshd и строка его шапки (`host.sshd_owner`), порты, которые sshd применил бы по
        конфигу (`host.sshd_effective`). Служба хоста не ответила о владельце — отказ общей формы; о портах —
        `effective = None`, владелец отдаётся. «Не узнать» и «владельца нет» — разные исходы."""

    @read
    @rule(ADMINS)
    def port_busy(self, port: Port) -> Busy | None:
        """Кто слушает порт (`host.port_busy`); `None` — свободен. Свой нынешний порт — тоже занят."""

    @act(time="script")
    @rule(ADMINS, via=ON_HOST)
    def port_change(self, port: Port) -> PortFact:
        """Принять смену таблицы и sshd на порт; ответ — `port()` после приёма (`change` — идущая смена; sshd уже
        слушал этот порт — таблица переставлена в вызове, `change` нет). Отказы до приёма, ничего не записано:
        идёт смена — `busy{why: job, kind: sshdport}`; `failed{why: foreign_owner}`, `failed{why: same}`,
        `failed{why: port_taken}`; отказ службы хоста (владельца или порты sshd не узнать — не менять). Таблица не
        встала или задание не начато — отказ, таблица на прежнем; ответ на запуск задания не пришёл — отказ, а
        смена стоит и доводится тактом. Сторона шлюза: смена кончается в вызове (`change` нет), sshd порт не
        принял — `failed{why: sshd}` (таблица возвращена); sshd не запущен — `failed{why: sshd_down}`."""


_ALL: Final = frozenset({"port", "owner", "port_busy", "port_change"})
SERVED: Final = {"server": _ALL, "gateway": _ALL}
