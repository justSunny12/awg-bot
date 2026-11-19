"""Подъём ключей пары (`reserve/pair/keys`) для тестов.

Договор (`pair/keys/api.py`): сборка `build(kernel, state, host, store, clock, *, guest_k)` — `kernel` (транзакции и
снимки), `state` (шов состояния `st_reserve`, ключи `rsv_keys` и `rsv_code`), `host: pair.api.PairHost` (только
`keys(iface)` — ключи линка пары, отказ службы хоста — `kernel.host.HostRefused`), `store:
pair.store.api.PairStore` (линк пары — `link()`), `clock`, `guest_k` (у гостевого экземпляра — вызываемое без
аргументов, отдающее `K` из его хранилища или `None`; у сервера — `None`). Чистые ящики — `build.boxes()`.
Случайность — `secrets` (тесты сверяют свойства, а не значения).

Ядро — над временной базой схемой ядра; `busy_ms` — срок ожидания чужого замка (тесту отказа замка — короткий).
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.kernel import schema
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.kernel.state import State
from awgbot.core.link.model import PairSecret
from tests5.kit import FakeClock, fake

LINK = "awgp0"
PSK = base64.b64encode(b"\xab" * 32).decode()          # заглушки ключей линка пары
PRIV = base64.b64encode(b"\xcd" * 32).decode()
PSK2 = base64.b64encode(b"\xef" * 32).decode()


class Rollback(Exception):
    """Вызывающий передумал: транзакция откатывается."""


def refusal(op: str = "link.pair_keys", code: str = "failed", why: str = "read") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why))   # type: ignore[arg-type]


@dataclass
class Rig:
    kernel: Kernel
    clock: FakeClock
    host: Any
    store: Any
    keys: Any
    state: State
    guest_k: Any = None

    def committed(self, fn: Callable[[Any], Any]) -> Any:
        with self.kernel.tx(immediate=True, owner="reserve") as cur:
            return fn(cur)

    def rolled_back(self, fn: Callable[[Any], Any]) -> None:
        try:
            with self.kernel.tx(immediate=True, owner="reserve") as cur:
                fn(cur)
                raise Rollback()
        except Rollback:
            pass

    def rebuilt(self) -> Any:
        """Процесс перезапущен: новые ключи той же сборкой над той же базой и теми же соседями."""
        self.keys = build_keys(self.kernel, self.state, self.host, self.store, self.clock.clock, self.guest_k)
        return self.keys

    def init(self) -> Any:
        return self.committed(self.keys.init)

    def secrets(self) -> list[str]:
        """Все секреты, которые сейчас знают ключи, — во всех видах, в каких они могли бы утечь в текст."""
        out: list[str] = []
        for raw in (self.keys.m(), self.keys.k()):
            if raw:
                out += [raw.hex(), raw.hex().upper(), base64.b64encode(raw).decode(), repr(raw)]
        code = self.keys.code()
        if code:
            out += [code, squeeze(code)]
        box = self.keys.code_box()
        if box is not None:
            out += [box.point, box.box]
        return out


def squeeze(code: str) -> str:
    """Код без разделителей групп."""
    return re.sub(r"[^0-9A-Za-z]", "", code)


def tampered(code: str) -> str:
    """Код с одним заменённым знаком (последним): контрольная сумма обязана его поймать."""
    last = code[-1]
    return code[:-1] + ("2" if last.upper() in "1IL" else "1")      # I и L читаются как 1


def groups(code: str) -> list[str]:
    return [g for g in re.split(r"[^0-9A-Za-z]+", code) if g]


def build_keys(kernel: Kernel, state: State, host: Any, store: Any, clock: Any, guest_k: Any = None) -> Any:
    from awgbot.agent.reserve.pair.keys import build
    return build.build(kernel, state, host, store, clock, guest_k=guest_k)


def boxes() -> Any:
    from awgbot.agent.reserve.pair.keys import build
    return build.boxes()


def kernel_at(path: Path, busy_ms: int | None = None) -> Kernel:
    """Ядро над свежей базой схемой ядра (как `tests5.kit.kernel_db`), со своим сроком ожидания замка."""
    kernel = Kernel(path) if busy_ms is None else Kernel(path, busy_timeout_ms=busy_ms)
    with kernel.tx(immediate=True):
        schema.create(kernel.conn(), schema.collect(()))
    kernel.rehook()
    return kernel


def make(tmp_path: Path, *, name: str = "keys.db", link: str | None = LINK,
         guest_k: Callable[[], bytes | None] | None = None, busy_ms: int | None = None) -> Rig:
    from awgbot.agent.reserve.pair.api import PairHost
    from awgbot.agent.reserve.pair.store.api import PairStore
    kernel = kernel_at(tmp_path / name, busy_ms)
    clock = FakeClock()
    state = State(kernel, "st_reserve", owner="reserve", strict=True, clock=clock.clock)
    host = fake(PairHost)
    host.answer("keys", PairSecret(psk=PSK, priv=PRIV))
    store = fake(PairStore)
    store.answer("link", link)
    keys = build_keys(kernel, state, host, store, clock.clock, guest_k)
    return Rig(kernel=kernel, clock=clock, host=host, store=store, keys=keys, state=state, guest_k=guest_k)


__all__ = ["LINK", "PRIV", "PSK", "PSK2", "Rig", "Rollback", "boxes", "build_keys", "groups", "kernel_at", "make",
           "refusal", "squeeze", "tampered"]
