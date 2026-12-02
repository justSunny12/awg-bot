"""Сопряжение в модели хоста шлюза: линк по токену с карантином, конфиг линка от сервера, полная обвязка заданием.

Скрипты поставки у стенда не идут: служба хоста стенда кладёт конфиг туда, куда его положил бы скрипт, и поднимает
линк. Рукопожатие линка — факт мира (`GatewayHost.link_handshake`), не следствие подъёма: живость задаёт сценарий.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from awgbot.core.job.model import Job, JobId, Started
from awgbot.core.link.model import Conf, GwEnv
from awgbot.core.model import Ran

if TYPE_CHECKING:
    from .host_gw import GatewayHost


@dataclass
class GwJoin:
    """Линк шлюза, поставленный сопряжением (`conf`; нет — тот, что стоял до стенда), задания полной обвязки и
    параметры обвязки сверх юнита, с которыми она ставилась."""
    owner: "GatewayHost | None" = None
    conf: Conf | None = None
    channel_port: int | None = None
    jobs: dict[str, str] = field(default_factory=dict)
    extra: GwEnv | None = None
    applied: list[Conf] = field(default_factory=list)   # конфиги линка от сервера по порядку

    def _up(self) -> None:
        assert self.owner is not None, "сопряжение без модели хоста шлюза"
        self.owner.link_up = True

    def gw_join(self, conf: Conf, channel_port: int | None) -> Ran[str]:
        """`link.gw_join`: линк на ключах токена поднят, карантин стоит."""
        self.conf, self.channel_port = conf, channel_port
        self._up()
        return Ran(end="ok", how="linked")

    def gw_link_apply(self, conf: Conf, iface_nets: tuple[str, ...], extra: GwEnv | None = None) -> Ran[str]:
        """`link.gw_link_apply`: тот же конфиг — без изменений, новый — перезапуском линка."""
        same = self.conf is not None and self.conf.lines == conf.lines
        self.conf = conf
        self.applied.append(conf)
        if extra is not None:
            self.extra = extra
        self._up()
        return Ran(end="ok", how="unchanged" if same else "restarted")

    def gw_join_finish(self, channel_port: int | None, extra: GwEnv) -> Started:
        """`link.gw_join_finish`: полная обвязка заданием; на стенде её шаги не идут — исход готов сразу."""
        job = JobId(f"{len(self.jobs) + 1:016x}")
        self.jobs[job] = "gwjoin"
        self.channel_port, self.extra = channel_port, extra
        return Started(job=job)

    def job_wait(self, id: str, seconds: int) -> Job:
        assert id in self.jobs, f"задания {id} модель хоста шлюза не ставила"
        return Job(id=JobId(id), kind=self.jobs[id], ran=Ran(end="ok", how="done"))  # type: ignore[arg-type]

    def link_get(self, kind: str) -> Any:
        """Конфиг линка, поставленный сопряжением; не ставился — `None` (модель отдаст свой прежний)."""
        return self.conf if kind == "link" else None


JOIN_ANSWERS: dict[str, str] = {
    "link.gw_join": "gw_join", "link.gw_link_apply": "gw_link_apply", "link.gw_join_finish": "gw_join_finish",
    "job.wait": "job_wait",
}

__all__ = ["GwJoin", "JOIN_ANSWERS"]
