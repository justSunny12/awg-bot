"""
agentports_updates_server.py — порты шага сервера над собой (`agent/updates/self/server.py`)
над прежним слоем.

Каждая операция зовёт прежний метод `services` или функцию прежнего пути по имени
в момент вызова: тесты подменяют `apply_update` и методы резерва на экземпляре,
`marks.revert_check` и `marks.install_busy` — на модуле меток, отметку процесса
`PROC` — на прежнем модуле шага (`domain/fleet/server.py`), и подмена доходит до
тела. Ступень — прежним методом `apply_update` экземпляра (его подменяют тесты),
её отказ переводится здесь в код договора применения — тем же правилом, что у
договорного `apply` своей установки (`_coded`). Фиксация и откат у службы хоста —
телом установки: отказ — кодом (`Refused`). Где прежний код спрашивал
`hasattr(self, …)` о соседе, порт отвечает «нет», если соседа нет.

Ход набора и его откат, замок такта шагу отдаёт сборка агента — модулем набора той
же сборки. Шаг у экземпляра один — собранный в агенте (`services.agent.updates_server`):
прежние методы зовут его.
"""
from __future__ import annotations

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.updates.fleet.ops import ReserveRefused
from awgbot.agent.updates.github.release import UpdateError
from awgbot.agent.updates.model import FETCH_FAILED, GENERATION, GUEST
from awgbot.agent.updates.self.server import StepPorts
from awgbot.common import config
from awgbot.domain.services import agentports_reserve
from awgbot.proto.errors import ApiError


def _coded(e: Exception) -> ApiError:
    """Отказ прежнего пути ступени — кодом договора применения, как его дал бы
    договорный `apply`: резерв и поколение — своим кодом с данными; отказ тела
    установки — его переводом; архив не скачался или sha256 — `fetch_failed`;
    гостевой экземпляр — `guest`; прочее — `internal`."""
    from awgbot.agent.updates.self import ops as self_ops
    from awgbot.infra.updates import install
    if isinstance(e, ReserveRefused):
        return ApiError("failed", dict(e.data))
    if isinstance(e, self_ops.BlockedError):
        b = e.blocked
        return ApiError("failed", {"why": GENERATION, "tag": b.tag, "generation": b.generation,
                                   "release_generation": b.release_generation})
    if isinstance(e, install.Refusal):
        return self_ops.refusal(e.refused)
    if isinstance(e, UpdateError):
        return ApiError("failed", {"why": FETCH_FAILED, **_said(e)})
    if isinstance(e, ServiceError) and config.GUEST:
        return ApiError("failed", {"why": GUEST})
    return ApiError("internal", _said(e))


SAID_MAX = 300                     # знаков слов отказа рядом с кодом — как хранил их ход


def _said(e: Exception) -> dict:
    """Слова отказа прежнего пути рядом с кодом (`said`): у отказа сети и у сбоя
    вне договора код один на все случаи, а человеку нужна сама причина («GitHub
    HTTP 500», «sha256 не совпал…») — её и показывает край; пусто — слова кода."""
    text = " ".join(str(e).split())[:SAID_MAX]
    return {"said": text} if text else {}


class _Marks:
    def guard_armed(self) -> bool:
        from awgbot.domain.selfupdate import marks
        return marks.guard_armed()

    def install_busy(self) -> bool:
        from awgbot.domain.selfupdate import marks
        return marks.install_busy()

    def revert_check(self) -> int:
        from awgbot.domain.selfupdate import marks
        return marks.revert_check()


class _Host:
    def installed(self) -> str:
        return config.INSTALLED_VERSION

    def commit(self) -> None:
        from awgbot.agent.updates.self import install
        from awgbot.infra.updates.install import CORE
        install.commit(CORE)

    def revert(self) -> None:
        from awgbot.agent.updates.self import install
        from awgbot.infra.updates.install import CORE
        install.revert(CORE)


class _Hooks:
    def __init__(self, services) -> None:
        self._s = services

    def apply(self, step, hold: str) -> None:
        try:
            self._s.apply_update(step, hold=hold)
        except ApiError:
            raise
        except Exception as e:                            # noqa: BLE001 — отказ ступени — кодом
            raise _coded(e) from e


class _Reserve:
    def __init__(self, services) -> None:
        self._s = services
        self._r = agentports_reserve.of(services)

    def present(self) -> bool:
        return hasattr(self._s, "reserve_hosting")

    def away(self) -> bool:
        return self._s.reserve_away()

    def hosting(self) -> bool:
        return self._r.hosting()

    def peer(self) -> str:
        return self._s.reserve_peer_name()

    def pause_cancel(self) -> None:
        self._r.quorum_pause(0)


class _Memory:
    def proc(self) -> str:
        from awgbot.domain.fleet import server
        return server.PROC


def ports(services) -> StepPorts:
    return StepPorts(marks=_Marks(), host=_Host(), hooks=_Hooks(services), reserve=_Reserve(services),
                     memory=_Memory())
