"""state.py — списки локальной сети со слов хоста: итог помощника списков, свои списки, отпечаток.

Итог последнего прогона помощник списков пишет строками `ключ=значение` (`updated_at`,
`domains`, `nets`, `rc`, `source`) временным файлом и переименованием — недописанный итог
читался бы как «списков нет». Доменов — ноль, когда файла фида нет: выключение VPN-транзита стирает фид, а
итог прежнего прогона остаётся. Есть ли сам помощник списков на диске — каждым чтением: его нет, если
обвязка выставлена не целиком, или его сняли руки, и тогда фиды применить нечем, ни свои, ни из канала. Свои списки — файлы своего экземпляра резолвера в `/etc/awg-gw/dns/conf.d`, запись — строка
`nftset=`. Полный список (`sync`) помощник умеет, если в его шапке есть метка.
"""
from __future__ import annotations

import hashlib
import re
from typing import Final

from awgbot.core.lan._res import DNSMASQ_D, LAN_DOMAIN, LAN_LISTS, LISTS_STATUS, OWN_FILES, SYNC_MARK, VPN_FEED
from awgbot.core.lan.model import DOMAINS, ListsState, OwnFiles, OwnLists, OwnPrint
from awgbot.core.os.host import Host, read_failed
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Moment

HEAD_MAX: Final = 8192                   # байт шапки помощника, где ищется метка
_LIST_LINE: Final = re.compile(r"^(vpn|ru) ([A-Za-z0-9][A-Za-z0-9.-]{0,252})$")


class LanState:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

    def lists(self) -> ListsState:
        try:
            text = self._host.read(LISTS_STATUS).decode("utf-8", "replace")
        except FileNotFoundError:
            text = None
        except OSError as e:
            raise read_failed(LISTS_STATUS, e) from None
        got: dict[str, str] = {}
        for line in (text or "").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                got[key.strip()] = value.strip()
        at = got.get("updated_at", "")
        source = got.get("source")
        vpn, ru = self.own_counts()
        return ListsState(updated_at=Moment(at) if SHAPES[Moment](at) else None,
                          domains=_int(got.get("domains")) if self._host.exists(f"{DNSMASQ_D}/{VPN_FEED}") else 0,
                          nets=_int(got.get("nets")),
                          ok=text is not None and got.get("rc") == "0",
                          source="channel" if source == "channel" else "net" if source == "net" else None,
                          own_vpn=vpn, own_ru=ru, own_sync=self._sync(),
                          lists_helper=self._host.exists(LAN_LISTS))

    def own_counts(self) -> tuple[int, int]:
        """Записей в своих списках «в туннель» и «напрямую» — по файлам резолвера."""
        vpn, ru = (self._count(name) for name in OWN_FILES)
        return vpn, ru

    def _count(self, name: str) -> int:
        try:
            text = self._host.read(f"{DNSMASQ_D}/{name}").decode("utf-8", "replace")
        except OSError:
            return 0
        return sum(1 for ln in text.splitlines() if ln.startswith("nftset="))

    def _sync(self) -> bool:
        try:
            head = self._host.read(LAN_DOMAIN, limit=1 << 20)[:HEAD_MAX].decode("utf-8", "replace")
        except (OSError, ApiError):
            return False
        return SYNC_MARK in head

    def print(self) -> OwnFiles:
        """sha256 обоих файлов своих списков: файла нет или он не прочитан — «-» на его месте; и есть ли каждый файл
        (не прочитан, но есть — есть)."""
        h = hashlib.sha256()
        present: list[bool] = []
        for name in OWN_FILES:
            try:
                h.update(self._host.read(f"{DNSMASQ_D}/{name}"))
                present.append(True)
            except FileNotFoundError:
                h.update(b"-")
                present.append(False)
            except OSError:
                h.update(b"-")
                present.append(True)
            h.update(b"\0")
        vpn, ru = present
        return OwnFiles(digest=OwnPrint(h.hexdigest()), vpn=vpn, ru=ru)


def own_of(out: str) -> OwnLists:
    """Вывод `list` помощника: строки «vpn <домен>» / «ru <домен>»; длиннее предела —
    `limit{why: domains}` (обрезанный список читался бы как удаление)."""
    vpn: list[str] = []
    ru: list[str] = []
    for line in out.splitlines():
        m = _LIST_LINE.match(line.strip())
        if m is None:
            continue
        (vpn if m.group(1) == "vpn" else ru).append(m.group(2))
    if len(vpn) > DOMAINS or len(ru) > DOMAINS:
        raise ApiError("limit", {"why": "domains", "max": DOMAINS})
    return OwnLists(tuple(vpn), tuple(ru))


def _int(raw: str | None) -> int:
    return int(raw) if raw is not None and raw.isascii() and raw.isdigit() and len(raw) <= 12 else 0


__all__ = ["LanState", "own_of"]
