"""Подставной сервер — второй конец канала шлюза над настоящим проводом (`agent/wire/envelope`, `gwchan/kinds`,
`gwchan/snapshot`): строки GL1 собирает и разбирает договор провода, а не литералы теста. Зеркало подставного шлюза
слотов (`tests5/slots/_gw.py`).

Правила провода (шапки `envelope.py`, `kinds.py`): ключ канала — `envelope.channel_key` от закрытого ключа линка
(тот же, что у шлюза); первое слово шлюза — `hello`, подписан без нонса и несёт нонс шлюза; первое слово сервера —
`role`, `join_eph` или `need_release` с нонсом сервера, подписано нонсом шлюза; дальше каждое слово подписано нонсом
получателя, `seq` у каждой стороны растёт. Каждая строка шлюза проверяется: подпись своим нонсом, растущий `seq`,
слово по словарю стороны шлюза. Не по форме — `AssertionError` (шлюз нарушил провод).

    srv = Srv(peer, PRIV, clock)
    hello = srv.hello()                      # первое слово шлюза: постоянная часть и тело по словарю
    srv.role(name="gw-one")                  # первое слово сервера
    srv.say("cfg", words.body("cfg"))        # слово сервера по словарю
    msg = srv.take("cfg_ack")                # следующее слово шлюза этого вида (прочие — в `got`)
    srv.raw_word("zz_new", {...})            # слово мимо словаря (чужой вид, порча формы, повтор `seq`)

Что подставной сервер даёт авторам тестов частей канала (`gw.lan`, `gw.own`, `gw.svc`, `gw.reserve`, `gw.rekey`,
`gw.join`, `gw.cfg`, `gw.keep`, `gw.upd`): слова сервера по словарю с подписью (`say`), приём ответов шлюза с проверкой
провода (`take`, `drain`), сборку резервной копии из `rst_part` (`relay_parts`), первое слово сопряжения
(`join_eph`), отказ другой линии (`need_release`) и слово чужой формы (`raw_first`).
"""
from __future__ import annotations

from typing import Any, Mapping

from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds, relay
from awgbot.proto.release import LINE, VERSION
from tests5.kit import FakeClock

from ._pipe import WAIT_S, Peer

SERVER_NONCE = b"\x5e" * envelope.NONCE_BYTES


class Srv:
    """Сервер одной сессии канала над соединением `peer` (`_pipe.Peer`)."""

    def __init__(self, peer: Peer, priv: str, clock: FakeClock, *, version: str = VERSION, line: str = LINE,
                 nonce: bytes = SERVER_NONCE) -> None:
        self.peer = peer
        self.clock = clock
        self.priv = priv
        self.key = envelope.channel_key(priv)
        self.version, self.line = version, line
        self.nonce = nonce
        self.gw_nonce = b""
        self.seq = -1
        self.last_in: int | None = None
        self.first: kinds.First | None = None
        self.hello_raw: dict[str, Any] = {}
        self.got: list[kinds.Message] = []

    # ── время и счёт ─────────────────────────────────────────────────────────
    def _now(self) -> float:
        return self.clock.now().timestamp()

    def _seq(self) -> int:
        self.seq += 1
        return self.seq

    # ── слова шлюза ──────────────────────────────────────────────────────────
    def hello(self, timeout: float = WAIT_S) -> kinds.Message:
        """Первое слово шлюза: подпись без нонса, постоянная часть формы 5.x (`kinds.first`), тело по словарю."""
        line = self.peer.line(timeout)
        if not line:
            raise AssertionError("шлюз закрыл соединение, не прислав hello")
        raw = envelope.unpack(self.key, line)
        first = kinds.first("gateway", raw)
        if first is None:
            raise AssertionError(f"первое слово шлюза не формы 5.x: {raw!r}")
        self.first = first
        self.gw_nonce = envelope.nonce_from(raw.get("nonce"))
        self.last_in = int(raw["seq"])                     # type: ignore[arg-type]
        self.hello_raw = dict(raw)
        msg = kinds.parse("gateway", raw)
        self.got.append(msg)
        return msg

    def take(self, kind: str | None = None, timeout: float = WAIT_S) -> kinds.Message:
        """Следующее слово шлюза (`kind` — первое слово этого вида; прочие копятся в `got`). Закрыл — ошибка."""
        while True:
            line = self.peer.line(timeout)
            if not line:
                raise AssertionError(f"шлюз закрыл соединение, не прислав {kind or 'слова'}; было: "
                                     f"{[m.kind for m in self.got]}")
            msg = self.parse_line(line)
            if kind is None or msg.kind == kind:
                return msg

    def parse_line(self, line: bytes) -> kinds.Message:
        raw = envelope.unpack(self.key, line, last_seq=self.last_in, nonce=self.nonce)
        self.last_in = int(raw["seq"])                     # type: ignore[arg-type]
        msg = kinds.parse("gateway", raw)
        self.got.append(msg)
        return msg

    def drain(self, marker: str = "installed", timeout: float = WAIT_S) -> list[kinds.Message]:
        """Все слова шлюза до слова-метки `marker` (без неё): тест сначала просит шлюз отправить метку
        (`api.send(marker, {})`) — слова, ушедшие раньше, приходят раньше неё (отправка по порядку)."""
        out: list[kinds.Message] = []
        while True:
            msg = self.take(timeout=timeout)
            if msg.kind == marker:
                return out
            out.append(msg)

    def rest(self, timeout: float = WAIT_S) -> list[kinds.Message]:
        """Слова шлюза до закрытия соединения (не закрыл за срок — `AssertionError`)."""
        out: list[kinds.Message] = []
        while True:
            line = self.peer.line(timeout)
            if not line:
                return out
            out.append(self.parse_line(line))

    # ── слова сервера ────────────────────────────────────────────────────────
    def role_body(self, **over: Any) -> dict[str, Any]:
        body: dict[str, Any] = {"nonce": envelope.nonce_b64(self.nonce), "active": True, "standby": False,
                                "name": "gw-one", "lan_virtual": [], "server": self.version, "line": self.line,
                                "adapters": []}
        body.update(over)
        return body

    def role(self, **over: Any) -> bytes:
        """Первое слово сервера обычной сессии (по словарю): версия и линия сервера, нонс сервера."""
        return self.say("role", self.role_body(**over))

    def role_raw(self, **over: Any) -> bytes:
        """`role` первым словом мимо `kinds.build` (поле, которое отправитель по словарю не прислал бы)."""
        return self.raw_word("role", self.role_body(**over))

    def role_again(self, **over: Any) -> bytes:
        """`role` посреди сессии (без нонса)."""
        body = self.role_body(**over)
        body.pop("nonce", None)
        return self.say("role", body)

    def need_release(self, need: str, line: str) -> bytes:
        return self.say("need_release", {"nonce": envelope.nonce_b64(self.nonce), "need": need, "line": line})

    def join_eph(self, eph: str, slot: int = 3, **over: Any) -> bytes:
        body: dict[str, Any] = {"nonce": envelope.nonce_b64(self.nonce), "server": self.version, "line": self.line,
                                "eph": eph, "slot": slot, "slot_name": "gw-one", "until": self.clock.moment()}
        body.update(over)
        return self.say("join_eph", body)

    def word(self, kind: str, body: Mapping[str, Any] | None = None) -> bytes:
        built = kinds.build(kind, dict(body or {}))          # type: ignore[arg-type]
        pad = kinds.WORDS[kind].pad                           # type: ignore[index]
        return envelope.pack(self.key, kind, built, now=self._now(), seq=self._seq(), pad=pad, nonce=self.gw_nonce)

    def say(self, kind: str, body: Mapping[str, Any] | None = None) -> bytes:
        line = self.word(kind, body)
        self.peer.write(line)
        return line

    def raw_word(self, kind: str, body: Mapping[str, Any] | None = None, *, seq: int | None = None,
                 nonce: bytes | None = None, key: bytes | None = None, send: bool = True) -> bytes:
        """Слово сервера мимо словаря (чужой вид, лишнее поле, порча формы, повтор `seq`, чужой нонс или ключ)."""
        line = envelope.pack(key or self.key, kind, dict(body or {}), now=self._now(),
                             seq=self._seq() if seq is None else seq,
                             nonce=self.gw_nonce if nonce is None else nonce)
        if send:
            self.peer.write(line)
        return line

    def raw_first(self, body: Mapping[str, Any], kind: str = "role") -> tuple[bytes, dict[str, Any]]:
        """Первое слово сервера чужой формы (без постоянной части 5.x), подписанное как есть; ответ — строка и то,
        что из неё отдаёт `envelope.unpack` шлюзу (слово «как есть» для `ForeignServer.seen`)."""
        line = self.raw_word(kind, body)
        return line, dict(envelope.unpack(self.key, line, nonce=self.gw_nonce))

    # ── сборка резервной копии ───────────────────────────────────────────────
    def relay_parts(self, timeout: float = WAIT_S) -> tuple[relay.Assembly, list[dict[str, Any]]]:
        """Принять части `rst_part` одной передачи до последней: сборка провода и тела частей по порядку."""
        parts: list[dict[str, Any]] = []
        asm: relay.Assembly | None = None
        while True:
            msg = self.take("rst_part", timeout)
            body = dict(msg.body)
            parts.append(body)
            if asm is None or not asm.same(body):
                asm = relay.Assembly(body)
            asm.add(body)
            if asm.done:
                return asm, parts


__all__ = ["SERVER_NONCE", "Srv"]
