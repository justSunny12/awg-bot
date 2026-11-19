"""Подставной шлюз — второй конец канала слота над настоящим проводом (`agent/wire/envelope`, `gwchan/kinds`,
`gwchan/snapshot`, `wire/sas`): строки GL1 собирает и разбирает договор провода, а не литералы теста.

Всё здесь — из договора провода (`slots.md` I.2, I.4, I.6): ключ канала — `envelope.channel_key` от закрытого
ключа шлюзовой стороны линка; первое слово стороны подписано без нонса и несёт свой нонс; слова после первого
слова второй стороны подписаны её нонсом; `seq` растёт. Догадка одна — транспорт (`Gw.transport`): как слушатель
слотов получает соединение, договор не называет; его подключит автор тестов канала (S8) в `_make.py`.
"""
from __future__ import annotations

import base64
import ipaddress
from typing import Any, Mapping

from awgbot.agent.wire import envelope, sas
from awgbot.agent.wire.gwchan import kinds, snapshot
from awgbot.core.link.model import Conf, ConfLine
from awgbot.proto.release import LINE, VERSION
from tests5.kit import FakeClock

SERVER_HOST = "203.0.113.10"                        # собственный адрес сервера (`configs.own_host`)


def key(byte: int) -> str:
    """Ключ-заглушка формы WireGuard (base64 от 32 байт), собранный в коде."""
    return base64.b64encode(bytes([byte]) * 32).decode()


def sides(cidr: str) -> tuple[str, str]:
    """Адреса сторон /30: сервер — первый адрес хоста, шлюз — второй."""
    hosts = list(ipaddress.ip_network(cidr).hosts())
    return str(hosts[0]), str(hosts[1])


class Gw:
    """Второй конец канала слота: строки GL1 собирает и разбирает настоящий провод.

    Ключ канала — `envelope.channel_key` от закрытого ключа шлюзовой стороны линка (`priv`); первое слово шлюза
    подписано без нонса и несёт свой нонс, слова после первого слова сервера — нонсом сервера; ответы сервера
    проверяются своим нонсом и растущим `seq`. Транспорт (сокет слушателя) — `transport`: его подключит автор
    тестов канала (S8)."""

    def __init__(self, slot: int, clock: FakeClock, *, priv: str | None = None, agent: str = VERSION,
                 line: str = LINE, host: str = "gw-host") -> None:
        self.slot = slot
        self.clock = clock
        self.priv = priv or key(0x40 + slot)
        self.key = envelope.channel_key(self.priv)
        self.nonce = bytes([slot]) * envelope.NONCE_BYTES
        self.agent, self.line, self.host = agent, line, host
        self.server_nonce = b""
        self.seq = -1
        self.last_in: int | None = None
        self.first: kinds.First | None = None
        self.got: list[kinds.Message] = []
        self.eph_priv, self.eph_pub = sas.new_pair()
        self.transport: Any = None

    # ── что сервер читает о шлюзовой стороне ─────────────────────────────────
    def side_conf(self, cidr: str, port: int) -> Conf:
        """Шлюзовая сторона линка (`link.slot_side`): закрытый ключ шлюза, адрес, ключ и адрес сервера."""
        _, gw_addr = sides(cidr)
        prefix = ipaddress.ip_network(cidr).prefixlen
        srv, _ = sides(cidr)
        lines = (ConfLine(section="Interface", index=0, key="PrivateKey", value=self.priv),
                 ConfLine(section="Interface", index=0, key="Address", value=f"{gw_addr}/{prefix}"),
                 ConfLine(section="Interface", index=0, key="Table", value="off"),
                 ConfLine(section="Peer", index=0, key="PublicKey", value=key(0x20)),
                 ConfLine(section="Peer", index=0, key="AllowedIPs", value=f"{srv}/32"),
                 ConfLine(section="Peer", index=0, key="Endpoint", value=f"{SERVER_HOST}:{port}"))
        return Conf(kind="link", lines=lines, stamp="1")

    # ── слова шлюза ──────────────────────────────────────────────────────────
    def _now(self) -> float:
        return self.clock.now().timestamp()

    def _seq(self) -> int:
        self.seq += 1
        return self.seq

    def hello_body(self, **fields: Any) -> dict[str, Any]:
        body: dict[str, Any] = {"proto": envelope.PROTO, "agent": self.agent, "line": self.line,
                                "nonce": envelope.nonce_b64(self.nonce), "lists_hash": "", "svc_hash": "",
                                "own_hash": ""}
        body.update(fields)
        return body

    def hello(self, **fields: Any) -> bytes:
        """Первое слово формы 5.x (по словарю): выпуск и линия шлюза, нонс, поля частей `fields`."""
        body = kinds.build("hello", self.hello_body(**fields))
        return envelope.pack(self.key, "hello", body, now=self._now(), seq=self._seq())

    def hello_other(self, line: str, agent: str | None = None) -> bytes:
        """`hello` формы 5.x другой линии (постоянная часть та же, линия своя)."""
        self.line, self.agent = line, agent or line
        return self.hello()

    def hello_raw(self, body: Mapping[str, Any], kind: str = "hello") -> bytes:
        """Первое слово как есть, мимо словаря (чужая форма, порча формы) — подписано ключом канала."""
        return envelope.pack(self.key, kind, dict(body), now=self._now(), seq=self._seq())

    def hello_42(self) -> bytes:
        """`hello` выпуска 4.2.0 литералом (`v4.2.0:awgbot/runtime/linkclient/session.py:90-114`): без `line`, с
        `caps` — чужая форма."""
        body = {"proto": 2, "agent": "4.2.0", "nonce": envelope.nonce_b64(self.nonce), "lists_hash": "",
                "svc_hash": "", "own_hash": "", "caps": ["id1", "keep1", "upd1", "quo1", "addr1"]}
        return self.hello_raw(body)

    def join_hello(self, join_id: str, **fields: Any) -> bytes:
        """`hello` сессии сопряжения (подписан ключом из закрытого ключа токена — `priv` шлюза этой заявки)."""
        return self.hello(join=join_id, eph=envelope.b64u(self.eph_pub), host=self.host, **fields)

    def sas_code(self, srv_eph_b64: str, join_id: str, slot: int | None) -> str:
        """Код подтверждения, который шлюз показал бы на своём экране."""
        srv_eph = envelope.unb64u(srv_eph_b64)
        k = sas.shared(self.eph_priv, srv_eph)
        return sas.code(join_id, slot, self.eph_pub, srv_eph, k)

    def word(self, kind: str, body: Mapping[str, Any] | None = None) -> bytes:
        """Слово шлюза после первого слова сервера: тело по словарю, подпись нонсом сервера, добивка вида."""
        built = kinds.build(kind, dict(body or {}))          # type: ignore[arg-type]
        pad = kinds.WORDS[kind].pad                           # type: ignore[index]
        return envelope.pack(self.key, kind, built, now=self._now(), seq=self._seq(), pad=pad,
                             nonce=self.server_nonce)

    def snap(self, **fields: Any) -> bytes:
        """Снимок шлюза: поля `snapshot.FIELDS` (`agent_version` — выпуск шлюза по умолчанию)."""
        body = {"agent_version": self.agent, "rev": 1, **fields}
        return self.word("snap", snapshot.pack(body))

    # ── слова сервера ────────────────────────────────────────────────────────
    def take(self, line: bytes | str) -> kinds.Message:
        """Слово сервера: подпись своим нонсом, `seq` растёт; первое — постоянная часть формы 5.x (`kinds.first`):
        нонс сервера запоминается. Не по форме — `AssertionError` (сервер нарушил провод)."""
        raw = envelope.unpack(self.key, line, last_seq=self.last_in, nonce=self.nonce)
        self.last_in = int(raw["seq"])                       # type: ignore[arg-type]
        if self.first is None:
            first = kinds.first("server", raw)
            if first is None:
                raise AssertionError(f"первое слово сервера не формы 5.x: {raw.get('t')!r}")
            self.first = first
            if raw.get("nonce"):
                self.server_nonce = envelope.nonce_from(raw["nonce"])
        msg = kinds.parse("server", raw)
        self.got.append(msg)
        return msg


__all__ = ["Gw", "SERVER_HOST", "key", "sides"]
