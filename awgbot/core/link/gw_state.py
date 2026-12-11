"""gw_state.py — обвязка шлюза со слов хоста: файл итога скрипта, стоящие конфиги, метка выпуска.

Файл итога (`gateway.status`) скрипт обвязки пишет при каждом применении строками
`КЛЮЧ=значение`: что он решил о помеченном устройстве, аплинк, линк, локальная сеть, порт и
фильтр sshd, роутер. Причина, по которой не встала локальная сеть, — кодом (`LAN_ERROR`);
значение не из перечня — поле пусто, строка в журнал.

Метка выпуска (`issued_at`) — секунды эпохи строкой; наружу — моментом.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Final, cast, get_args

from awgbot.core.link import allow
from awgbot.core.link._res import GW_ETC, GW_STATUS, ISSUED, LINK_IF, RSV_IF, UPLINK_IF
from awgbot.core.link.gw_env import PATH as UNIT_PATH
from awgbot.core.link.gw_env import GwEnvFile
from awgbot.core.link.model import Conf, ConfKind, GwMark, GwState, GwUplinkState, LanFail
from awgbot.core.os.host import Host, read_failed, write_failed
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, Addr4, IfName, Moment, Port, WgKey

log = logging.getLogger("awgbot.core")

GUESS_S: Final = 1.0                     # `awg show …` для догадки об аплинке: несколько вызовов в классе «чтение»
MARKS: Final = frozenset(get_args(GwMark))
UPLINKS: Final = frozenset(get_args(GwUplinkState))
LAN_FAILS: Final = frozenset(get_args(LanFail))
# имя процесса со слов `ss` (comm — до 15 знаков); иное — «не узнать», в текст администратору не идёт
_PROC: Final = re.compile(r"[A-Za-z0-9._@:+-]{1,32}")


def status_of(text: str, installed: bool) -> GwState:
    got: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            got[key.strip()] = value.strip()
    mark = got.get("GW_STATUS", "")
    uplink = got.get("UPLINK", "")
    lan_fail = got.get("LAN_ERROR", "")
    if lan_fail and lan_fail not in LAN_FAILS:
        log.warning("итог обвязки: причина локальной сети без кода из перечня")
        lan_fail = ""
    pub, up_if, lan_if = got.get("GATEWAY_PUBKEY", ""), got.get("UPLINK_IF", ""), got.get("LAN_IF", "")
    lan_addr, router = got.get("LAN_ADDR", ""), got.get("ROUTER", "")
    holder, holder_addr = got.get("LAN_HOLDER", ""), got.get("LAN_HOLDER_ADDR", "")
    if holder_addr == "*":                       # `ss` так называет все адреса — договор называет их 0.0.0.0
        holder_addr = "0.0.0.0"
    if lan_fail != "lan_port53":
        holder, holder_addr = "", ""
    elif holder and not _PROC.fullmatch(holder):
        if holder != "?":                        # «?» — скрипт имени не увидел
            log.warning("итог обвязки: имя чужого слушателя порта 53 не по форме")
        holder = ""
    port = got.get("SSH_PORT", "")
    allowed = got.get("SSH_ALLOW_COUNT", "")
    return GwState(
        installed=installed, applied=True,
        mark=cast(GwMark, mark if mark in MARKS else "unmarked"),
        gateway_pubkey=WgKey(pub) if SHAPES[WgKey](pub) else None,
        uplink=cast(GwUplinkState, uplink if uplink in UPLINKS else ""),
        uplink_if=IfName(up_if) if SHAPES[IfName](up_if) else None,
        link_up=got.get("LINK") == "up", lan_mode=got.get("LAN") == "1",
        lan_if=IfName(lan_if) if SHAPES[IfName](lan_if) else None,
        lan_addr=Addr4(lan_addr) if SHAPES[Addr4](lan_addr) else None,
        lan_fail=cast(LanFail, lan_fail),
        ssh_port=Port(int(port)) if port.isascii() and port.isdigit() and 0 < int(port) < 65536 else None,
        ssh_filter=got.get("SSH_FILTER") == "1",
        ssh_allow_count=int(allowed) if allowed.isascii() and allowed.isdigit() else 0,
        router=Addr4(router) if SHAPES[Addr4](router) else None,
        lan_holder=holder, lan_holder_addr=Addr4(holder_addr) if SHAPES[Addr4](holder_addr) else None)


class GwStateFiles:
    def __init__(self, host: Host, env: GwEnvFile, *, conf_dir: str) -> None:
        self._host: Final = host
        self._env: Final = env
        self._conf_dir: Final = conf_dir.rstrip("/")

    def state(self) -> GwState:
        installed = self._host.exists(UNIT_PATH)
        try:
            text = self._host.read(GW_STATUS).decode("utf-8", "replace")
        except FileNotFoundError:
            return GwState(installed, False, "unmarked", None, "", None, False, False, None, None, "", None,
                           False, 0, None)
        except OSError as e:
            raise read_failed(GW_STATUS, e) from None
        return status_of(text, installed)

    def conf_path(self, kind: ConfKind) -> str:
        if kind == "link":
            return f"{self._conf_dir}/{self._env.get().link_if or LINK_IF}.conf"
        uplink = self.state().uplink_if if self._host.exists(GW_STATUS) else None
        return f"{self._conf_dir}/{uplink or self._uplink_guess() or UPLINK_IF}.conf"

    def _uplink_guess(self) -> str | None:
        """Аплинк, когда итог обвязки его не назвал (файла итога ещё нет, в нём нет `UPLINK_IF`):
        интерфейс AWG, чей Endpoint — тот же хост, что у линка (тот же сервер), иначе
        единственный интерфейс, кроме линка и линка к резерву прежних выпусков. Не узнать — `None` (умолчание).
        Знаний агента не нужно — только ядро."""
        link = self._env.get().link_if or LINK_IF
        names = [n for n in self._awg(["show", "interfaces"]).split()
                 if SHAPES[IfName](n) and n not in (link, RSV_IF)]
        if len(names) < 2:                       # единственный — он и есть (с тем же Endpoint или без)
            return names[0] if names else None
        link_host = self._endpoint_host(link)
        same = [n for n in names if link_host and self._endpoint_host(n) == link_host]
        return same[0] if len(same) == 1 else None

    def _endpoint_host(self, iface: str) -> str:
        """Хост Endpoint первого пира интерфейса (`awg show <if> endpoints`); нет — пусто."""
        for line in self._awg(["show", iface, "endpoints"]).splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1] != "(none)":
                return parts[1].rsplit(":", 1)[0].strip("[]")
        return ""

    def _awg(self, args: list[str]) -> str:
        """Вывод `awg` при коде 0; программы нет, отказ, срок — пусто: догадка об аплинке, а не факт."""
        try:
            done = self._host.run(["awg", *args], timeout=GUESS_S, ok=range(256))
        except ApiError:
            return ""
        return done.out if done.code == 0 else ""

    def link_get(self, kind: ConfKind) -> Conf | None:
        if kind not in ("link", "uplink"):
            raise invalid("kind", "enum")
        path = self.conf_path(kind)
        try:
            text = self._host.read(path).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(path, e) from None
        try:
            return allow.lines_of(text, kind)
        except ValueError as e:
            log.info("конфиг %s не по белому списку: %s", kind, e)   # причина — в журнал: в отказе только место
            raise read_failed(path, OSError(22, "whitelist")) from None

    def issued(self) -> Moment | None:
        try:
            raw = self._host.read(ISSUED).decode("ascii", "replace").strip()
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(ISSUED, e) from None
        if not (raw.isascii() and raw.isdigit()) or len(raw) > 12:
            return None
        return Moment(datetime.fromtimestamp(int(raw)).astimezone().isoformat(timespec="seconds"))

    def issued_put(self, at: Moment) -> bool:
        ts = int(datetime.fromisoformat(at).timestamp())
        try:
            have = self._host.read(ISSUED).decode("ascii", "replace").strip()
        except FileNotFoundError:
            have = ""
        except OSError as e:
            raise read_failed(ISSUED, e) from None
        if have == str(ts):
            return False
        try:
            self._host.mkdir(GW_ETC, mode=0o755)        # каталог обвязки кладёт её скрипт — с теми же правами
            self._host.write(ISSUED, f"{ts}\n".encode(), mode=0o600)
        except OSError as e:
            raise write_failed(ISSUED, e) from None
        return True


__all__ = ["status_of", "GwStateFiles"]
