"""gwserver.py — сборка модулей агента на шлюзе.

У шлюза нет ни профилей, ни устройств, ни подписок: его агент — идентичность
(администратор сервера — участник с ролью и привязками, его называет сопряжение),
права и модули самого шлюза (канал и документ, обвязка локальной сети, монитор,
свои списки). Модули шлюза добавляются сюда по мере переноса; порт не назван —
модуля в сборке нет.
"""
from __future__ import annotations

from typing import Callable, Final

from awgbot.agent import acks
from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.access.ops import Access
from awgbot.agent.gw import attn as gw_attn
from awgbot.agent.gw import ops as gw_ops
from awgbot.agent.gw.cfg import ops as cfg_ops
from awgbot.agent.gw.join import ops as join_ops
from awgbot.agent.gw.keep import ops as keep_ops
from awgbot.agent.gw.report import ops as report_ops
from awgbot.agent.gw.reserve import ops as reserve_ops
from awgbot.agent.gw.upd import ops as upd_ops
from awgbot.agent.gw.host import ops as host_ops
from awgbot.agent.gw.lan import ops as lan_ops
from awgbot.agent.gw.mon import ops as mon_ops
from awgbot.agent.gw.own import ops as own_ops
from awgbot.agent.gw.ssh import ops as ssh_ops
from awgbot.agent.gw.svc import ops as svc_ops
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Events
from awgbot.agent.notify.eventq.ops import EventQ
from awgbot.agent.settings import files as settings_files
from awgbot.agent.settings import ops as settings_ops
from awgbot.agent.updates.self import ops as updates_self_ops


class _NoOwners:
    """Владение для модуля прав: на шлюзе профилей и устройств нет."""

    def profile_of(self, participant: int) -> tuple[ProfileId | None, ProfileId | None, str]:
        return None, None, ""

    def held(self, holder: ProfileId) -> list[DeviceId]:
        return []

    def device_owners(self, device: DeviceId) -> tuple[ProfileId | None, ProfileId | None]:
        return None, None


class GwAgent:
    """Модули агента одной установки шлюза."""

    def __init__(self, kernel: Kernel, *, clock: Clock, actor: Callable[[], str | None] = call_actor,
                 cfg: cfg_ops.Ports | None = None, join: join_ops.Ports | None = None,
                 keep: keep_ops.Ports | None = None, upd: upd_ops.Ports | None = None,
                 report: report_ops.Ports | None = None,
                 host: host_ops.Ports | None = None, mon: mon_ops.Ports | None = None,
                 lan: lan_ops.Ports | None = None, own: own_ops.Ports | None = None,
                 svc: svc_ops.Ports | None = None, ssh: ssh_ops.Ports | None = None,
                 relay: gw_ops.Relay | None = None,
                 reserve: reserve_ops.Ports | None = None,
                 updates_self: updates_self_ops.Ports | None = None,
                 mailbox: Callable[[], bool] | None = None) -> None:
        """`actor` — актор текущего вызова у всех модулей. `cfg` — документа
        конфигурации с сервера (аплинк и смена ключей линка — его части), `join` —
        сопряжения, `keep` — копии настроек на сервере, `upd` — команды
        обновления, `report` — доклада серверу: порты над прежним агентом (соседи,
        хост, база прежнего слоя). `host`, `mon`, `lan`, `own`, `svc` — порты
        модулей хоста шлюза (линк и обвязка, монитор, VPN-транзит, свои списки,
        сервисы соседних сетей): фасады хоста, база и шаги прежнего слоя; `ssh` —
        SSH-доступа шлюза (sshd, файл и таблица обвязки); `reserve` — стороны
        резерва (линк к резерву, зонды кворума, обвязка, запись у авторитетного
        сервера, файлы состояния, сосед — обход через линк к резерву). Порт не назван — модуля
        в сборке нет. `relay` — отправка серверу сразу после
        ответа на вопрос и восстановления (клиент канала процесса); не назван —
        ответ ждёт новой сессии в очереди. `updates_self` — своей установки (та же,
        что у сервера AWG: ступень по команде сервера, итог после перезапуска,
        перезапуск, уборка снимка данных). `mailbox` — подключён ли ящик почты шлюза
        (настройкам: аварии на e-mail без ящика не включаются)."""
        self.kernel: Final = kernel
        self.clock: Final = clock
        # очередь событий этой установки: модули выпускают в неё, интерфейсы забирают и подтверждают
        self.events: Final = Events(kernel, clock=clock)
        self.identity: Final = Identity(kernel, clock=clock, actor=actor, completes={},
                                        profiled=lambda participant: False)
        # свой канал к администратору (бот, в котором он активирован) и число ждущих его без канала
        self.attn: Final = gw_attn.Attn(kernel, identity=self.identity, events=self.events,
                                        token=cfg.host.bot_token if cfg is not None else lambda: "",
                                        push=relay.snapshot if relay is not None else None)
        # очередь глазами терминала: последние события, ждущие администратора, подтверждение показа
        # (подтверждённый показ меняет число ждущих — снимок серверу сразу)
        self.eventq: Final = gw_attn.Shown(EventQ(self.events, clock=clock), self.attn)
        self.access: Final = Access(identity=self.identity, owners=_NoOwners(), actor=actor, snapshot=kernel.snapshot)
        # настройки установки: файлы conf
        self.settings: Final = settings_ops.Settings(conf=settings_files.Files(), mailbox=mailbox)
        self.cfg: Final = None if cfg is None else cfg_ops.Cfg(clock=clock, ports=cfg, identity=self.identity,
                                                               events=self.events)
        self.join: Final = None if join is None else join_ops.Join(clock=clock, ports=join, identity=self.identity)
        self.keep: Final = None if keep is None else keep_ops.Keep(clock=clock, ports=keep, events=self.events)
        self.upd: Final = None if upd is None else upd_ops.Upd(clock=clock, ports=upd)
        self.report: Final = None if report is None else report_ops.Report(clock=clock, ports=report)
        self.host: Final = None if host is None else host_ops.Host(clock=clock, ports=host)
        self.mon: Final = None if mon is None else mon_ops.Mon(clock=clock, ports=mon, events=self.events,
                                                               attn=self.attn.field)
        self.lan: Final = None if lan is None else lan_ops.Lan(clock=clock, ports=lan, events=self.events)
        self.own: Final = None if own is None else own_ops.Own(clock=clock, ports=own)
        self.svc: Final = None if svc is None else svc_ops.Svc(clock=clock, ports=svc)
        self.ssh: Final = None if ssh is None else ssh_ops.Ssh(clock=clock, ports=ssh, events=self.events)
        # сторона резерва: раздел и линк к резерву, пересылка, гостевой канал, голосующий кворума
        self.reserve: Final = None if reserve is None else reserve_ops.GwReserve(ports=reserve, events=self.events)
        self.updates_self: Final = (None if updates_self is None else
                                    updates_self_ops.SelfUpdate(kernel, clock=clock, ports=updates_self,
                                                                events=self.events))
        # договор шлюза (вопросы, ответы, восстановление, здоровье, экраны бота шлюза) — над
        # документом, копией настроек, хостом и монитором (без любого из них договора в сборке
        # нет) и частями экранов: SSH-доступ, VPN-транзит, свои списки, доклад, обновление
        self.gw: Final = (None if self.cfg is None or self.host is None or self.mon is None else
                          gw_ops.Gw(clock=clock, cfg=self.cfg, keep=self.keep, host=self.host, mon=self.mon,
                                    relay=relay, ssh=self.ssh, lan=self.lan, own=self.own, report=self.report,
                                    upd=self.upd, attn=self.attn))
        acks.wire(self.events, acks.gateway(self))
