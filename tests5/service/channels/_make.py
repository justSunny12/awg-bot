"""Как тесты поднимают модуль `channels.telegram` — все догадки о том, чего договор не называет, в одном месте.

Модуль поднимается сборкой (`tests5.kit.stand`) над подставной службой хоста (`FakeHost` под настоящей
стороной хоста модуля), с ботом на месте портов `TgExec`/`Ui` (подставной сосед по протоколу либо «бота
нет» — каждый вызов `unavailable`) и с подставной парой (`Pair`).

Сборка — по докстроке `channels/telegram/build.py`:
- `channels.telegram.build.build(base, *, host, tg, ui, pair, net, ui_dir, monotonic, name_wait_s)`; `ui_dir` —
  каталог ждущих частей интерфейса (здесь — `tmp_path/ui-wait`), `monotonic` — монотонные часы срока смены
  токена (здесь — `FakeClock.monotonic` стенда: срок наступает по `shift`);
- сторона хоста — `channels.telegram._host.core.Core(host_client)`;
- исполнения «соседа нет» у владельца порта: `serves.NoExec()`, `serves.NoUi()`, `serves.NoPair()`;
  исполнение порта очереди «диалог открыт» — `serves.Dialog(telegram_api)`;
- сеть анонсов RIPEstat — по протоколу `_net.Net`: `announced(asn, url) -> (префиксы, код неудачи)`, `url` —
  шаблон из настройки (подстановку `{asn}` делает сеть модуля); `FakeRipe` ниже;
- смена токена: `adapter_put` ждёт, что бот на новом токене ответит, кто он (`adapter_up` → `Ui.identity`);
  `adapter_up` зовёт провод агента после привета перезапущенного бота — здесь его зовёт подставная служба
  хоста `bot_host()`, когда «перезапускает» бота (`unit.adapter_put`).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.kernel.wiring import Plug
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock, FakeHost, bound, fake, plugged, stand

TOKEN = "123456789:DUMMY" + "a" * 30                        # форма токена: номер бота, двоеточие, ≥ 20 знаков
OLD_TOKEN = "987654321:DUMMY" + "b" * 30
BOT_ID = 123456789


class Absent:
    """«Бота нет» по протоколу порта: каждый вызов — `unavailable` (как заглушка провода без соединения)."""

    def __init__(self, proto: type) -> None:
        self._proto = proto
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or not hasattr(self._proto, name):
            raise AttributeError(name)

        def call(*args: Any, **kw: Any) -> Any:
            self.calls.append(name)
            raise ApiError("unavailable", {"via": "bot"})
        return call


class FakeRipe:
    """Анонсы сетей по номерам AS (`by_asn`); `down` — источник не отвечает (код `fetch`, а не «анонсов нет»)."""

    def __init__(self, by_asn: Mapping[int, Sequence[str]] | None = None) -> None:
        self.by_asn = {k: list(v) for k, v in (by_asn or {}).items()}
        self.down = False
        self.asked: list[tuple[int, str]] = []

    def announced(self, asn: int, url: str) -> tuple[list[str], str]:
        self.asked.append((asn, url))
        if self.down:
            return [], "fetch"
        return list(self.by_asn.get(asn, ())), ""


def bot_host() -> FakeHost:
    """Служба хоста с частью бота: `unit.adapter_put` принимает токен дескриптором (`secrets` — что пришло),
    «перезапускает» бота — зовёт `restarted` (провод агента: привет бота → `adapter_up`), `unit.adapter_settle`
    держит новый файл либо возвращает прежний (`kept` — есть ли принятый прежний)."""
    from awgbot.core.unit.model import AdapterPut
    h = FakeHost()
    secrets: list[bytes] = []
    kept: list[bool] = []
    restarted: list[Callable[[], None]] = []

    def put(adapter: str, secret: int) -> AdapterPut:
        try:
            os.lseek(secret, 0, os.SEEK_SET)
        except OSError:
            pass                                          # канал, а не файл: читаем с текущего места
        secrets.append(os.read(secret, 4096))
        prev = bool(kept)
        for hello in restarted:
            hello()
        return AdapterPut(prev=prev)

    def settle(adapter: str, accepted: bool) -> str:
        if accepted:
            kept.append(True)
            return "kept"
        return "restored" if kept else "off"

    h.answer_with("unit.adapter_put", put)
    h.answer_with("unit.adapter_settle", settle)
    h.secrets = secrets                                   # type: ignore[attr-defined]
    h.restarted = restarted                               # type: ignore[attr-defined]
    return h


def stand_tg(tmp_path: Path, *, role: str = "server", host: FakeHost | None = None, tg: Any = None, ui: Any = None,
             pair: Any = None, net: FakeRipe | None = None, settings: dict[str, object] | None = None,
             clock: FakeClock | None = None) -> Any:
    """`tg`/`ui` — подключённый бот (подставной сосед); `None` — бота нет (`Absent`)."""
    from awgbot.agent.channels.telegram import build as telegram_build
    from awgbot.agent.channels.telegram._host import core as telegram_host
    host = host or FakeHost()
    clock = clock or FakeClock()
    pair = pair if pair is not None else no_pair()
    tg_place: Plug[Any] = plugged(Absent(telegram_api.TgExec), tg)
    ui_place: Plug[Any] = plugged(Absent(telegram_api.Ui), ui)
    st = stand(telegram_build.build, "channels.telegram", tmp_path, role=role, settings=settings,  # type: ignore[arg-type]
               clock=clock, host=telegram_host.Core(host), tg=tg_place, ui=ui_place,
               pair=bound(pair, "channels.telegram.pair"), net=net or FakeRipe(), ui_dir=Path(tmp_path) / "ui-wait",
               monotonic=clock.monotonic)
    restarted = getattr(host, "restarted", None)
    if isinstance(restarted, list):
        restarted.append(st.api.adapter_up)               # бот перезапущен → привет → провод зовёт adapter_up
    st.fakehost = host                                     # type: ignore[attr-defined]
    st.tg_place = tg_place                                 # type: ignore[attr-defined]
    st.ui_place = ui_place                                 # type: ignore[attr-defined]
    return st


def no_pair() -> Any:
    """Пары нет: `paired`/`serving` — ложь, прочее не зовётся."""
    p = fake(telegram_api.Pair)
    p.answer("paired", False)
    p.answer("serving", False)
    return p


def pair(*, serving: bool = False) -> Any:
    p = fake(telegram_api.Pair)
    p.answer("paired", True)
    p.answer("serving", serving)
    p.answer("took", None)
    p.answer("guest_allow", None)
    p.answer("poll_said", None)
    return p


def serves_no_pair() -> telegram_api.Pair:
    from awgbot.agent.channels.telegram import serves as telegram_serves
    made: telegram_api.Pair = telegram_serves.NoPair()
    return made


def serves_dialog(api: Any) -> Any:
    from awgbot.agent.channels.telegram import serves as telegram_serves
    return telegram_serves.Dialog(api)


__all__ = ["Absent", "BOT_ID", "FakeRipe", "OLD_TOKEN", "TOKEN", "bot_host", "no_pair", "pair", "serves_dialog",
           "serves_no_pair", "stand_tg"]
