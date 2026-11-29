"""Как тесты поднимают модуль `channels.telegram` — все догадки о том, чего договор не называет, в одном месте.

Модуль поднимается сборкой (`tests5.kit.stand`) над подставной службой хоста (`FakeHost` под настоящей
стороной хоста модуля), с ботом на месте порта `Ui` (подставной сосед по протоколу либо «бота
нет» — каждый вызов `unavailable`).

Сборка — по докстроке `channels/telegram/build.py`:
- `channels.telegram.build.build(base, *, host, ui, ui_dir, monotonic, name_wait_s)`; `ui_dir` —
  каталог ждущих частей интерфейса (здесь — `tmp_path/ui-wait`), `monotonic` — монотонные часы срока смены
  токена (здесь — `FakeClock.monotonic` стенда: срок наступает по `shift`);
- сторона хоста — `channels.telegram._host.core.Core(host_client)`;
- исполнение «соседа нет» у владельца порта: `serves.NoUi()`; исполнение порта очереди «диалог открыт» —
  `serves.Dialog(telegram_api)`;
- смена токена: `adapter_put` ждёт, что бот на новом токене ответит, кто он (`adapter_up` → `Ui.identity`);
  `adapter_up` зовёт провод агента после привета перезапущенного бота — здесь его зовёт подставная служба
  хоста `bot_host()`, когда «перезапускает» бота (`unit.adapter_put`).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.kernel.wiring import Plug
from awgbot.proto.errors import ApiError
from tests5.kit import FakeClock, FakeHost, plugged, stand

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


def bot_host() -> FakeHost:
    """Служба хоста с частью бота: `unit.adapter_put` принимает токен дескриптором (`secrets` — что пришло),
    «перезапускает» бота — зовёт `restarted` (провод агента: привет бота → `adapter_up`), `unit.adapter_settle`
    держит новый файл либо возвращает прежний (`kept` — есть ли принятый прежний). `file` — что лежит файлом
    (`[]` — ничего); `fail_after` — причины отказа `failed` после того, как файл лёг (`enable` | `restart`, по одной
    на вызов): не в ожидании итога отложенное возвращается на место, в ожидании — нет, как у службы хоста."""
    from awgbot.core.unit.model import AdapterPut
    from awgbot.agent.kernel.host import HostRefused
    from awgbot.proto.errors import HostRefusal
    h = FakeHost()
    secrets: list[bytes] = []
    kept: list[bool] = []
    restarted: list[Callable[[], None]] = []
    file: list[bytes] = []
    aside: list[bytes] = []
    pending: list[bool] = []
    fail_after: list[str] = []

    def put(adapter: str, secret: int) -> AdapterPut:
        try:
            os.lseek(secret, 0, os.SEEK_SET)
        except OSError:
            pass                                          # канал, а не файл: читаем с текущего места
        token = os.read(secret, 4096)
        secrets.append(token)
        if not pending:
            aside[:] = file
        file[:] = [token]
        if fail_after:
            if not pending:
                file[:] = aside
            raise HostRefused(HostRefusal(op="unit.adapter_put", code="failed", why=fail_after.pop(0)))
        pending[:] = [True]
        prev = bool(kept)
        for hello in restarted:
            hello()
        return AdapterPut(prev=prev)

    def settle(adapter: str, accepted: bool) -> str:
        pending.clear()
        if accepted:
            kept.append(True)
            return "kept"
        file[:] = aside
        return "restored" if kept else "off"

    h.answer_with("unit.adapter_put", put)
    h.answer_with("unit.adapter_settle", settle)
    h.secrets = secrets                                   # type: ignore[attr-defined]
    h.restarted = restarted                               # type: ignore[attr-defined]
    h.file = file                                         # type: ignore[attr-defined]
    h.fail_after = fail_after                             # type: ignore[attr-defined]
    return h


def stand_tg(tmp_path: Path, *, role: str = "server", host: FakeHost | None = None, ui: Any = None,
             settings: dict[str, object] | None = None, clock: FakeClock | None = None) -> Any:
    """`ui` — подключённый бот (подставной сосед); `None` — бота нет (`Absent`)."""
    from awgbot.agent.channels.telegram import build as telegram_build
    from awgbot.agent.channels.telegram._host import core as telegram_host
    host = host or FakeHost()
    clock = clock or FakeClock()
    ui_place: Plug[Any] = plugged(Absent(telegram_api.Ui), ui)
    st = stand(telegram_build.build, "channels.telegram", tmp_path, role=role, settings=settings,  # type: ignore[arg-type]
               clock=clock, host=telegram_host.Core(host), ui=ui_place, ui_dir=Path(tmp_path) / "ui-wait",
               monotonic=clock.monotonic)
    restarted = getattr(host, "restarted", None)
    if isinstance(restarted, list):
        restarted.append(st.api.adapter_up)               # бот перезапущен → привет → провод зовёт adapter_up
    st.fakehost = host                                     # type: ignore[attr-defined]
    st.ui_place = ui_place                                 # type: ignore[attr-defined]
    return st


def serves_dialog(api: Any) -> Any:
    from awgbot.agent.channels.telegram import serves as telegram_serves
    return telegram_serves.Dialog(api)


__all__ = ["Absent", "BOT_ID", "OLD_TOKEN", "TOKEN", "bot_host", "serves_dialog", "stand_tg"]
