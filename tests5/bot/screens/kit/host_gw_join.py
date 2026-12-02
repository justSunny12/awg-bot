"""Постановки сопряжения в модели хоста шлюза: линк по токену, конфиг линка от сервера, полная обвязка заданием,
параметры юнита обвязки, транзакция аплинка, метка выпуска, токен части бота.

Скрипты поставки у стенда не идут: служба хоста стенда кладёт конфиг туда, куда его положил бы скрипт, и поднимает
интерфейс. Рукопожатие — не следствие подъёма: у пары его решает провод (`host_wire`), у стенда одной роли — поле
модели (`GatewayHost.link_handshake`), которое ставит сценарий.
"""
from __future__ import annotations

import dataclasses
import os
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.host import HostRefused
from awgbot.core.job.model import Job, JobId, Started
from awgbot.core.link.model import Conf, GwEnv, GwEnvPut, UplinkKeys
from awgbot.core.model import Ran
from awgbot.core.unit.model import SECRET_MAX, AdapterPut
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Moment

if TYPE_CHECKING:
    from .host_gw import GatewayHost

# форма токена адаптера по договору `unit.adapter_put`: номер бота из цифр, двоеточие, не меньше 20 знаков
TOKEN = re.compile(r"[0-9]+:[A-Za-z0-9_-]{20,}")


@dataclass
class GwJoin:
    """Что поставили на шлюз сопряжение и первый документ сервера: линк (`conf`; нет — тот, что стоял до стенда),
    задания полной обвязки и параметры сверх юнита, записанные в юнит параметры, аплинк с копией прежнего до итога
    транзакции, метка выпуска, токен части бота с отложенным прежним до итога включения."""
    owner: "GatewayHost | None" = None
    conf: Conf | None = None
    channel_port: int | None = None
    jobs: dict[str, str] = field(default_factory=dict)
    extra: GwEnv | None = None
    applied: list[Conf] = field(default_factory=list)   # конфиги линка от сервера по порядку
    written: dict[str, Any] = field(default_factory=dict)   # поля юнита обвязки, записанные `gw_env_put`
    reasserts: int = 0                                   # перезапусков обвязки по параметрам юнита
    uplink: Conf | None = None                           # поставленный аплинк; нет — тот, что стоял до стенда
    uplink_prev: Conf | None = None                      # копия прежнего на время транзакции
    uplink_open: bool = False
    issued: str | None = None                            # метка выпуска конфигурации на хосте
    adapter_token: str | None = None                     # токен в файле адаптера части бота
    adapter_prev: str | None = None                      # прежний, отложенный до итога включения
    adapter_had: bool = False                            # прежний файл был
    adapter_waiting: bool = False                        # включение ждёт итога
    join_fails: int = 0                                  # сколько следующих заданий полной обвязки отказывают
    failed_jobs: set[str] = field(default_factory=set)   # задания полной обвязки, кончившиеся отказом

    def _host(self) -> "GatewayHost":
        assert self.owner is not None, "сопряжение без модели хоста шлюза"
        return self.owner

    def _kick(self, wire: Any) -> None:
        if wire is not None:
            wire.kick()

    # ── линк ────────────────────────────────────────────────────────────────
    def gw_join(self, conf: Conf, channel_port: int | None) -> Ran[str]:
        """`link.gw_join`: линк на ключах токена поднят, карантин стоит."""
        self.conf, self.channel_port = conf, channel_port
        host = self._host()
        host.link_up = True
        self._kick(host.link_wire)
        return Ran(end="ok", how="linked")

    def gw_link_apply(self, conf: Conf, iface_nets: tuple[str, ...], extra: GwEnv | None = None) -> Ran[str]:
        """`link.gw_link_apply`: тот же конфиг — без изменений, новый — перезапуском линка."""
        same = self.conf is not None and self.conf.lines == conf.lines
        self.conf = conf
        self.applied.append(conf)
        if extra is not None:
            self.extra = extra
        host = self._host()
        host.link_up = True
        if not same:
            self._kick(host.link_wire)
        return Ran(end="ok", how="unchanged" if same else "restarted")

    def gw_join_finish(self, channel_port: int | None, extra: GwEnv) -> Started:
        """`link.gw_join_finish`: полная обвязка заданием; на стенде её шаги не идут — исход готов сразу."""
        job = JobId(f"{len(self.jobs) + 1:016x}")
        self.jobs[job] = "gwjoin"
        if self.join_fails > 0:
            self.join_fails -= 1
            self.failed_jobs.add(job)                    # скрипт обвязки упал: юнита нет, параметры не легли
            return Started(job=job)
        self.channel_port, self.extra = channel_port, extra
        return Started(job=job)

    def job_wait(self, id: str, seconds: int) -> Job:
        assert id in self.jobs, f"задания {id} модель хоста шлюза не ставила"
        if id in self.failed_jobs:
            return Job(id=JobId(id), kind=self.jobs[id],  # type: ignore[arg-type]
                       ran=Ran(end="refused", why="pkg_install", text="DUMMY apt failed"))
        return Job(id=JobId(id), kind=self.jobs[id], ran=Ran(end="ok", how="done"))  # type: ignore[arg-type]

    def link_get(self, kind: str) -> Any:
        """Конфиг, поставленный здесь; не ставился — `None` (модель решит, стоял ли он до стенда)."""
        return self.conf if kind == "link" else self.uplink

    def uplink_now(self) -> Conf | None:
        """Аплинк, поставленный транзакцией (провод сверяет его ключ с пирами сервера)."""
        return self.uplink

    # ── юнит обвязки ────────────────────────────────────────────────────────
    def env_over(self, base: GwEnv) -> GwEnv:
        """Параметры юнита: что было до стенда, поверх — параметры полной обвязки сопряжения, поверх — записанное.
        Юнита нет (до `install`) — всё не задано, как у службы хоста: прежних значений без юнита не бывает."""
        if not self.unit():
            return GwEnv()
        over = {} if self.extra is None else {
            f.name: getattr(self.extra, f.name) for f in dataclasses.fields(GwEnv)
            if getattr(self.extra, f.name) is not None}
        return dataclasses.replace(base, **{**over, **self.written})

    def unit(self) -> bool:
        """Юнит обвязки стоит: шлюз подключён до стенда либо полная обвязка сопряжения (`install`) поставлена."""
        return self._host().joined or any(k == "gwjoin" and j not in self.failed_jobs for j, k in self.jobs.items())

    def gw_env_put(self, patch: GwEnv, drop: tuple[str, ...] = ()) -> GwEnvPut:
        """`link.gw_env_put`: названные поля записаны, поля из `drop` сняты; в ответе — прежние значения тех же
        полей и какие из них не были заданы. Режим локальной сети — тот же факт, что у обвязки (`gw_state`). Юнита
        обвязки нет (до `install`) — переписывать нечего: отказ `invalid(unit, absent)`, как у службы хоста."""
        host = self._host()
        if not self.unit():
            raise HostRefused(HostRefusal(op="link.gw_env_put", code="invalid", why="absent", detail="",
                                          path="unit"))
        before = host.gw_env()
        named = {f.name: getattr(patch, f.name) for f in dataclasses.fields(GwEnv)
                 if getattr(patch, f.name) is not None}
        named.update(dict.fromkeys(drop))
        prev = {k: getattr(before, k) for k in named}
        unset = tuple(k for k, v in prev.items() if v is None or v == ())
        for key, value in named.items():
            if key == "lan_mode":
                host.lan_mode = bool(value)
            self.written[key] = value
        return GwEnvPut(changed=host.gw_env() != before, prev=GwEnv(**prev), dropped=unset)  # type: ignore[arg-type]

    def gw_reassert(self) -> Ran[str]:
        """`link.gw_reassert`: обвязка заново по параметрам юнита — у стенда шаги не идут, исход готов сразу."""
        self.reasserts += 1
        return Ran(end="ok", how="done")

    # ── аплинк ──────────────────────────────────────────────────────────────
    def gw_uplink_begin(self, conf: Conf, uplink_if: str, keys: UplinkKeys, wait: int) -> Ran[str]:
        """`link.gw_uplink_begin`: ключи признания — в юнит, новый конфиг стоит, прежний отложен до итога."""
        host = self._host()
        self.written.update(gateway_pubkey=keys.pub, gateway_prev_pubkey=keys.prev_pub)
        now = host.gw_link_get("uplink")
        if now is not None and now.lines == conf.lines:
            return Ran(end="ok", how="unchanged")
        self.uplink_prev, self.uplink, self.uplink_open = now, conf, True
        self._kick(host.uplink_wire)
        return Ran(end="ok", how="installed")

    def gw_uplink_end(self, uplink_if: str, commit: bool, restore: UplinkKeys | None = None) -> Ran[str]:
        """`link.gw_uplink_end`: принят — копия прежнего прочь; нет — прежний на место (не было — аплинк снят) и
        прежние ключи признания. Транзакции не было — «без изменений»."""
        if not self.uplink_open:
            return Ran(end="ok", how="unchanged")
        self.uplink_open = False
        if commit:
            self.uplink_prev = None
            return Ran(end="ok", how="committed")
        self.uplink, self.uplink_prev = self.uplink_prev, None
        if restore is not None:
            self.written.update(gateway_pubkey=restore.pub, gateway_prev_pubkey=restore.prev_pub)
        self._kick(self._host().uplink_wire)
        return Ran(end="ok", how="reverted")

    # ── метка выпуска ───────────────────────────────────────────────────────
    def gw_issued(self) -> Moment | None:
        """`link.gw_issued`: не записывалась — `None`."""
        return None if self.issued is None else Moment(self.issued)

    def gw_issued_put(self, at: str) -> bool:
        """`link.gw_issued_put`: та же метка — файл не трогается."""
        changed, self.issued = self.issued != at, at
        return changed

    # ── адаптер части бота ──────────────────────────────────────────────────
    def adapter_put(self, adapter: str, secret: int) -> AdapterPut:
        """`unit.adapter_put`: токен из дескриптора; прежний файл отложен до итога (второе включение до итога
        прежним считает тот же отложенный)."""
        token = os.pread(int(secret), SECRET_MAX + 1, 0).decode("ascii", errors="replace").strip()
        if len(token) > SECRET_MAX or not TOKEN.fullmatch(token):
            raise HostRefused(HostRefusal(op="unit.adapter_put", code="invalid", why="shape", detail="",
                                          path="secret"))
        if not self.adapter_waiting:
            self.adapter_had, self.adapter_prev, self.adapter_waiting = (
                self.adapter_token is not None, self.adapter_token, True)
        self.adapter_token = token
        return AdapterPut(prev=self.adapter_had)

    def adapter_settle(self, adapter: str, accepted: bool) -> str:
        """`unit.adapter_settle`: принят — `kept`; отказ — прежний на место (`restored`) либо адаптер выключен
        (`off`); итога никто не ждёт — `idle`."""
        if not self.adapter_waiting:
            return "idle"
        self.adapter_waiting = False
        prev, self.adapter_prev = self.adapter_prev, None
        if accepted:
            return "kept"
        self.adapter_token = prev if self.adapter_had else None
        return "restored" if self.adapter_had else "off"


JOIN_ANSWERS: dict[str, str] = {
    "link.gw_join": "gw_join", "link.gw_link_apply": "gw_link_apply", "link.gw_join_finish": "gw_join_finish",
    "job.wait": "job_wait", "link.gw_env_put": "gw_env_put", "link.gw_reassert": "gw_reassert",
    "link.gw_uplink_begin": "gw_uplink_begin", "link.gw_uplink_end": "gw_uplink_end",
    "link.gw_issued": "gw_issued", "link.gw_issued_put": "gw_issued_put",
    "unit.adapter_put": "adapter_put", "unit.adapter_settle": "adapter_settle",
}

__all__ = ["GwJoin", "JOIN_ANSWERS", "TOKEN"]
