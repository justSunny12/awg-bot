"""links.py — стороны постоянных линков слотов в зоне и счётчики пиров интерфейсов зоны.

Сторона линка слота — конфиг в каталоге линков зоны (0600; его поднимают оболочка зоны и
подъём клона) и интерфейс в пространстве зоны. Каталог линков — в каталоге состояния службы
хоста (root, 0700): в нём закрытые ключи сторон, и путь к нему не проходит через каталоги,
которые пишет кто-то ещё (иначе подменённое звено увело бы запись root в чужой каталог) (`awglink`, `awglink2`… — имена по номеру
слота, как их раздаёт скрипт зоны). Конфиг агент присылает строками, текст собирает служба
хоста. В пространство зоны входит программа `ip` (`ip netns exec`, `ip -n`), как и скрипт
зоны. Имя интерфейса — только из тех, что в зоне бывают: сторона линка слота и клоны
интерфейсов основы, названные в состоянии зоны. Иное имя — отказ до запуска программы:
чтением зоны не опросить произвольный интерфейс, действием — не снять клон или veth.
"""
from __future__ import annotations

import posixpath
import re
from typing import Callable, Final

from awgbot.core.iface.model import PeerState
from awgbot.core.link.model import Conf
from awgbot.core.os import awgdump
from awgbot.core.os.host import Host, errno_word, read_failed, tail, write_failed
from awgbot.core.zone.confs import render_link
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import IfName

SHOW_S: Final = 4.0                                   # чтение счётчиков: класс «чтение», ответ успевает уйти
DEL_S: Final = 10.0
CONF_MAX: Final = 64 * 1024
# сторона линка слота в зоне: слот 1 — `awglink`, дальше с номером (как называет скрипт зоны)
_SLOT_LINK: Final = re.compile(r"awglink(?:[2-9]|[1-9][0-9])?")


def slot_link(iface: str) -> bool:
    return _SLOT_LINK.fullmatch(iface) is not None


class Links:
    def __init__(self, host: Host, *, zone: str, links: str, clones: Callable[[], frozenset[str]]) -> None:
        """`zone` — имя пространства зоны; `links` — каталог сторон линков (над ним — каталог
        модуля в каталоге состояния службы хоста); `clones` — клоны из состояния зоны."""
        self._host: Final = host
        self._zone: Final = zone
        self._dir: Final = links.rstrip("/")
        self._clones: Final = clones

    def iface_show(self, iface: IfName) -> tuple[PeerState, ...]:
        if not (slot_link(iface) or iface in self._clones()):
            raise invalid("iface", "unknown")
        try:
            done = self._host.run(["ip", "netns", "exec", self._zone, "awg", "show", iface, "dump"], timeout=SHOW_S,
                                  ok=range(256))
        except ApiError as e:
            # вывод начинается с закрытого ключа интерфейса: хвост, собранный хостом по сроку, в отказ не идёт
            raise ApiError(e.name, {k: v for k, v in e.data.items() if k != "detail"}) from None
        if done.code != 0:
            # интерфейса или самого пространства нет — отказ, а не «пиров нет»: счётчик не прочитан
            raise ApiError("failed", {"why": "show", "program": "awg", "code": done.code, "detail": tail(done.err)})
        return awgdump.parse(done.out)

    def link_put(self, iface: IfName, conf: Conf) -> bool:
        if not slot_link(iface):
            raise invalid("iface", "shape")
        text = render_link(conf).encode("utf-8")
        path = f"{self._dir}/{iface}.conf"
        try:
            if self._host.regular(path) and self._host.read(path, limit=CONF_MAX) == text:
                return False
        except ApiError as e:
            if e.name != "limit":
                raise
        except FileNotFoundError:
            pass
        except OSError as e:
            raise read_failed(path, e) from None
        try:
            self._host.mkdir(posixpath.dirname(self._dir), mode=0o700)
            self._host.mkdir(self._dir, mode=0o700)
            self._host.chmod(self._dir, 0o700)
        except OSError as e:
            raise ApiError("failed", {"why": "dir", "path": self._dir, "detail": errno_word(e)}) from None
        try:
            self._host.write(path, text, mode=0o600)
        except OSError as e:
            raise write_failed(path, e) from None
        return True

    def link_del(self, iface: IfName) -> bool:
        if not slot_link(iface):
            raise invalid("iface", "shape")
        path = f"{self._dir}/{iface}.conf"
        done = self._host.run(["ip", "-n", self._zone, "link", "del", iface], timeout=DEL_S, ok=range(256))
        dropped = done.code == 0
        if not dropped and self._host.run(["ip", "-n", self._zone, "link", "show", "dev", iface], timeout=SHOW_S,
                                          ok=range(256)).code == 0:
            raise ApiError("failed", {"why": "link_del", "program": "ip", "code": done.code,
                                      "detail": tail(done.err or done.out)})
        # не снялся, потому что нет его (или самого пространства), — снимать нечего; конфиг — прочь в любом случае
        try:
            removed = self._host.remove(path)
        except OSError as e:
            raise write_failed(path, e) from None
        return dropped or removed
