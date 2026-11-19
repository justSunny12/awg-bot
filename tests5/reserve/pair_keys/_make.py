"""Подъём ключей пары (`reserve/pair/keys`) для тестов.

Договор (`pair/keys/api.py`): сборка `Keys(state, host, store, events, clock, *, guest_k)` — `state` (шов состояния
`st_reserve`, ключ `rsv_keys`), `host: pair.api.PairHost` (только ключи линка пары), `store: pair.store.api.PairStore`
(линк пары), `events` (очередь событий ядра), `clock`, `guest_k` (у гостевого экземпляра — источник `K` из его
хранилища, у сервера — `None`). Случайность — `secrets` (тесты сверяют свойства, а не значения).

Догадки (договор их не называет; на стыке правится только этот файл):
- функция сборки — `build.build(...)` подпакета с именами аргументов докстроки; `guest_k` — именованный;
- `guest_k` гостевой сборки — вызываемое без аргументов, отдающее `bytes | None`;
- чистые ящики `Boxes` — `build.boxes()` (без аргументов), иначе класс `build.Boxes()`;
- метод `PairHost`, которым ключи читают секрет линка, — `keys(iface) -> core.link.model.PairSecret` (докстрока
  `Keys` зовёт его `link.pair_keys`), отказ службы хоста — `kernel.host.HostRefused`;
- линк пары подпакет узнаёт у `store.link()`.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.kernel.state import State
from awgbot.core.link.model import PairSecret
from tests5.kit import EventLog, FakeClock, fake, kernel_db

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
    events: EventLog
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
        self.keys = build_keys(self.state, self.host, self.store, self.events, self.clock.clock, self.guest_k)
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


def build_keys(state: State, host: Any, store: Any, events: Any, clock: Any, guest_k: Any = None) -> Any:
    from awgbot.agent.reserve.pair.keys import build    # лениво: тела может ещё не быть
    return build.build(state, host, store, events, clock, guest_k=guest_k)


def boxes() -> Any:
    from awgbot.agent.reserve.pair.keys import build
    made = getattr(build, "boxes", None)
    if made is None:
        made = getattr(build, "Boxes")
    return made()


def make(tmp_path: Path, *, name: str = "keys.db", link: str | None = LINK,
         guest_k: Callable[[], bytes | None] | None = None) -> Rig:
    from awgbot.agent.reserve.pair.api import PairHost
    from awgbot.agent.reserve.pair.store.api import PairStore
    kernel = kernel_db(tmp_path / name)
    clock = FakeClock()
    events = EventLog("reserve", kernel=kernel)
    state = State(kernel, "st_reserve", owner="reserve", strict=True, clock=clock.clock)
    host = fake(PairHost)
    host.answer("keys", PairSecret(psk=PSK, priv=PRIV))
    store = fake(PairStore)
    store.answer("link", link)
    keys = build_keys(state, host, store, events, clock.clock, guest_k)
    return Rig(kernel=kernel, clock=clock, events=events, host=host, store=store, keys=keys, state=state,
               guest_k=guest_k)


__all__ = ["LINK", "PRIV", "PSK", "PSK2", "Rig", "Rollback", "boxes", "build_keys", "groups", "make", "refusal",
           "squeeze", "tampered"]
