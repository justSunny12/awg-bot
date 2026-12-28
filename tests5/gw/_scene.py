"""Общее стендов модулей шлюза: что ушло серверу и пришло от него, обход такта, сборка стороны хоста."""
from __future__ import annotations

import importlib
from typing import Any, Callable, Mapping

from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.host.model import Env, Link, Probe, Stale, Uplink
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import kinds
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock, FakeHost, Stand
from tests5.kit.hostlog import HostLog


def server_word(kind: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
    """Тело слова сервера, как его разобрал словарь."""
    return kinds.parse("server", {"t": kind, **body}).body                       # type: ignore[arg-type]


def said(channel: Any, kind: str) -> list[Mapping[str, Any]]:
    """Тела слов `kind`, ушедших серверу подставным каналом (`send` или `queue`), — разобранные словарём стороны
    шлюза."""
    return [kinds.parse("gateway", {"t": kind, **dict(call.args["body"])}).body for call in channel.calls
            if call.op in ("send", "queue") and call.args["kind"] == kind]


class GwScene(HostLog):
    """Сцена модуля шлюза: журнал службы хоста и подставной канал (`channel` ставит сцена модуля)."""

    channel: Any

    def said(self, kind: str) -> list[Mapping[str, Any]]:
        return said(self.channel, kind)


def server_now() -> Server:
    return Server(role="active", standby=True, slot_name="gw-one", version=None, lan_virtual=())


def handler(part: Any, kind: str) -> Callable[[Mapping[str, Any]], None]:
    """Разбор слова `kind` частью канала модуля."""
    words = part.words()
    assert kind in words, f"часть {part.name()} не разбирает слово {kind!r} (разбирает {sorted(words)})"
    return words[kind]                                                              # type: ignore[no-any-return]


def env_read(gw_host: Any) -> Env | None:
    """Строки юнита глазами обхода: то, что сейчас отвечает подставной `gw.host.env`; отказ — обход их не прочитал."""
    try:
        return gw_host.env()                                                        # type: ignore[no-any-return]
    except (HostRefused, ApiError):
        return None


def quiet_probe(gw_host: Any) -> Probe:
    """Обход такта для шага монитора у модуля, которому из него нужны только строки юнита: линк жив, аплинка нет."""
    env = env_read(gw_host)
    link = Link(up=True, alive=True, handshake="fresh", rx=0, tx=0, addr="10.99.0.2/30",       # type: ignore[arg-type]
                peer=None, month="2026-01", month_rx=0, month_tx=0,                                    # type: ignore[arg-type]
                at="2026-01-15T12:00:00+03:00", handshake_at="2026-01-15T12:00:00+03:00")              # type: ignore[arg-type]
    uplink = Uplink(iface=None, handshake="absent", endpoint="", endpoint_is_ip=False, device="",
                    rule=None, route=None)
    return Probe(link=link, uplink=uplink, table=None, plumbing=gw_host.plumbing(), checks=(), stale=Stale(),
                 env=env, peer=None)


def host_side(pkg: str, client: FakeHost, clock: FakeClock) -> Any:
    return importlib.import_module(pkg + "._host.core").Core(client, monotonic=clock.monotonic)


def watch_tx(st: Stand, scene: Any) -> None:
    """Отмечать вызовы службы хоста и перевыставления обвязки, сделанные внутри транзакции базы потока (глубина
    транзакции ядра)."""
    scene.in_tx = lambda: getattr(st.kernel._txl, "depth", 0) > 0                   # noqa: SLF001


def check(checks: tuple[Any, ...], code: str) -> Any:
    found = [c for c in checks if c.code == code]
    assert found, f"проверки {code!r} нет среди {[c.code for c in checks]}"
    return found[0]


__all__ = ["GwScene", "check", "env_read", "handler", "host_side", "quiet_probe", "said", "server_now", "server_word", "watch_tx"]
