"""Как тесты поднимают модуль `channels.telegram` — все догадки о том, чего договор не называет, в одном месте.

Модуль поднимается сборкой (`tests5.kit.stand`) над подставной службой хоста (`FakeHost` под настоящей
стороной хоста модуля), с ботом на месте портов `TgExec`/`Ui` (подставной сосед по протоколу либо «бота
нет» — каждый вызов `unavailable`) и с подставной парой (`Pair`).

Догадки (на стыке правится только этот файл):
- `channels.telegram.build.build(base, *, host, tg, ui, pair, net)` — набросок `roles.server` (§1.4);
- сторона хоста — `channels.telegram._host.core.Core(host_client)` (тот же набросок);
- исполнения «соседа нет» у владельца порта: `serves.NoExec()`, `serves.NoUi()`, `serves.NoPair()`;
  исполнение порта очереди «диалог открыт» — `serves.Dialog(telegram_api)`;
- сеть анонсов RIPEstat (`_net.py`) — `FakeRipe` ниже: `announced(asn, url) -> (префиксы, текст ошибки)`
  (форма прежнего `fetch_announced(asn, url)`, договор её не называет);
- срок, за который бот на новом токене должен назвать себя (`adapter_put`), договор не называет; тест
  «Telegram не ответил» двигает подставные часы на час при каждом вопросе боту — если модуль меряет срок
  своими часами процесса (`Base.clock`), исход наступает сразу.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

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
    """Анонсы сетей по номерам AS (`by_asn`); `down` — источник не отвечает (ошибка, а не «анонсов нет»)."""

    def __init__(self, by_asn: Mapping[int, Sequence[str]] | None = None) -> None:
        self.by_asn = {k: list(v) for k, v in (by_asn or {}).items()}
        self.down = False
        self.asked: list[tuple[int, str]] = []

    def announced(self, asn: int, url: str) -> tuple[list[str], str]:
        self.asked.append((asn, url))
        if self.down:
            return [], "URLError: DUMMY"
        return list(self.by_asn.get(asn, ())), ""


def stand_tg(tmp_path: Path, *, role: str = "server", host: FakeHost | None = None, tg: Any = None, ui: Any = None,
             pair: Any = None, net: FakeRipe | None = None, settings: dict[str, object] | None = None,
             clock: FakeClock | None = None) -> Any:
    """`tg`/`ui` — подключённый бот (подставной сосед); `None` — бота нет (`Absent`)."""
    from awgbot.agent.channels.telegram import build as telegram_build
    from awgbot.agent.channels.telegram._host import core as telegram_host
    host = host or FakeHost()
    pair = pair if pair is not None else no_pair()
    tg_place: Plug[Any] = plugged(Absent(telegram_api.TgExec), tg)
    ui_place: Plug[Any] = plugged(Absent(telegram_api.Ui), ui)
    st = stand(telegram_build.build, "channels.telegram", tmp_path, role=role, settings=settings,  # type: ignore[arg-type]
               clock=clock, host=telegram_host.Core(host), tg=tg_place, ui=ui_place,
               pair=bound(pair, "channels.telegram.pair"), net=net or FakeRipe())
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


__all__ = ["Absent", "BOT_ID", "FakeRipe", "OLD_TOKEN", "TOKEN", "no_pair", "pair", "serves_dialog",
           "serves_no_pair", "stand_tg"]
