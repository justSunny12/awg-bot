"""server.py — часть пакета fleet (см. __init__): шаг сервера AWG над собой —
ступень вперёд с удержанием, фиксация и откат набора, откат сторожем —
переходник над шагом сервера своей установки агента
(`awgbot/agent/updates/self/server.py`, правила шага — `_step.py` там же) и
разбором отката сторожем в модуле набора (`agent/updates/fleet/_rollback.py`).

Память процесса — здесь, одна на процесс, а не на сборку: отметка процесса
(`PROC`: шаг, начатый этим процессом, ещё не мог дойти до конца; её подменяют
тесты — «новый процесс»). Шаг читает её портом в момент вызова. Сроки шага —
те же объекты, что у тела. Уведомление об откате сторожем строит notes.py из
факта модуля — прежним текстом, адресатом и признаками.

Шаг называет причины кодом; прежние вызывающие, называющие их словами, — значение
прежнего вида: код по тем же словам (words.py). Отказ фиксации или отката у службы
хоста шаг отдаёт кодом тела — здесь он становится прежними словами отказа.
"""
from __future__ import annotations

from awgbot.agent.updates.model import Reason
from awgbot.agent.updates.self._step import SPAWN_GRACE_S, STEP_MAX_S  # noqa: F401 — прежние имена

from .notes import rolled_back
from .order import FleetOut
from .state import new_id
from .words import Words

PROC = new_id()                 # этот процесс: шаг, начатый им, ещё не мог дойти до конца


def _step(services):
    """Шаг сервера этого экземпляра — собранный в агенте рядом с набором."""
    return services.agent.updates_server


def _code(reason, main: bool) -> Reason:
    """Причина кодом; слова прежнего вызывающего — тем же переводом, что строку прежнего вида."""
    if isinstance(reason, Reason):
        return reason
    return Words().reason_of(str(reason or ""), main) or Reason(why="server_apply_failed" if main else "gateway")


class FleetServerMixin:
    """Сервер AWG — шаг набора над собой."""

    def fleet_server_settled(self) -> bool:
        """Сервер не посреди своего шага: сторож не взведён и отметки шага нет."""
        return _step(self).settled()

    def _fleet_server_mark(self, run: dict, kind: str, want: str) -> None:
        _step(self).mark(run, kind, want)

    def _fleet_server_wait(self, run: dict, out: FleetOut) -> bool:
        """True — сервер посреди шага (ждём факта) или шаг только что признан
        неудавшимся (out уже несёт откат); False — можно идти дальше."""
        return _step(self).wait(run, out)

    def fleet_server_act(self, out: FleetOut) -> FleetOut:
        """Исполнить out.server (после того, как живое сообщение показало шаг):
        apply — ступень сервера с удержанием прежнего (id хода); commit —
        прежнее прочь; revert — прежнее на место. Отказ — следующий такт.
        Отказ службы хоста фиксации или отката — `UpdateError` прежними словами."""
        from awgbot.infra.updates import install
        try:
            return _step(self).act(out)
        except install.Refused as e:
            raise install.Refusal(install.words(e), e) from None

    def fleet_server_failed(self, reason) -> FleetOut:
        """Ступень сервера не запустилась (сеть GitHub, sha256, место) — сервер
        на прежнем: шаг снимается, откат того, что успели. Причина — кодом
        (`Reason`) или словами прежнего вызывающего."""
        return _step(self).failed(_code(reason, True))

    def fleet_server_revert_failed(self, reason) -> FleetOut:
        """Откатить сервер нечем (прежнего кода нет) — остальные откатываются дальше."""
        return _step(self).revert_failed(_code(reason, True))

    # ── старт процесса: откат сервера сторожем ──────────────────────────────

    def fleet_on_start(self) -> FleetOut:
        """Сторож вернул прежнюю версию сервера (метка awg-bot.sh): уведомление; в ходе
        — снимается только последний шаг сервера (сторож вернул одну ступень),
        остальное откатывается обратным ходом. Ход разбирается один раз (метка
        помечается `taken`), метка уходит, когда уведомление доставлено: не дошло
        (Telegram недоступен — частая причина самого отката) — повторит следующий
        старт или такт набора, тем же текстом."""
        part = self.agent.fleet
        return rolled_back(self, part.rolled(), part.rolled_told)

    def fleet_rolled_pending(self) -> bool:
        """Уведомление об откате сторожем ещё не доставлено (такт набора повторит)."""
        return self.agent.fleet.rolled_pending()
