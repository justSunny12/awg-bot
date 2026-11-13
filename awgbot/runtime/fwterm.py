"""fwterm.py — фильтр входа на сокете агента: исполнитель договора `firewall` для терминала.

Команда терминала (`awg-bot firewall …`) зовёт операции модуля файервола по
сокету агента и в Telegram сама не ходит. То, что вокруг действия делала она,
пока ходила в модуль в своём процессе, делает здесь процесс службы — тем же
путём (`infra.tgsend`, те же тексты и кнопки) и в том же порядке:

- перед новой пробой — итог прошлой, если о нём ещё никто не сказал: иначе в
  чате остались бы две кнопки отката, одна из них — к закрытой пробе;
- начало пробы — сообщение администратору с кнопками «Подтвердить», «Откатить
  сейчас» и «Скрыть»; его номер — модулю (`trial_attach`): к итогу сообщение
  уберут. Номер уходит и в ответе: по нему команда говорит, ушло ли сообщение;
- итог, который получил терминал (подтверждение, откат, выключение фильтра),
  — новым сообщением со звуком, сообщение о начале пробы убирается.

Модуль здесь — свой экземпляр над теми же портами, что у прежнего слоя: итог,
который такт планировщика взял на доставку, аренда держит за экземпляром, и
этот экземпляр его второй раз не возьмёт — как не брал процесс команды.

Факты о хосте, без которых таблица не собирается (внешние интерфейсы при
молчащей службе хоста), прежний слой отдаёт своим исключением со словами; с
провода оно ушло бы безымянным сбоем. Здесь оно — отказ службы хоста с теми же
словами (`op: facts`, слова — в `detail`): команда говорит их, как говорила,
когда собирала таблицу сама.
"""
from __future__ import annotations

import contextlib
import dataclasses
from typing import Any, Iterator

from awgbot.agent.firewall.model import (Added, Entries, FwState, Off, OpenPorts, Preview, Removed, RolledBack, Synced,
                                         Trial, TrialEnd, TrialId, TrialSeconds, UserName)
from awgbot.agent.firewall.ops import Firewall
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

FACTS = "facts"                                          # операция в отказе: таблица не собралась по фактам хоста


@contextlib.contextmanager
def _facts_refused() -> Iterator[None]:
    """Факт о хосте не узнать — отказ службы хоста словами прежнего слоя."""
    from awgbot.infra import nftguard
    try:
        yield
    except nftguard.GuardError as e:
        raise ApiError("unavailable", {"via": "core", "op": FACTS, "code": "unavailable", "why": "",
                                       "detail": str(e)}) from None


def fw_cb(key: str, val: str = "") -> str:
    """callback_data кнопки раздела «🛡 SSH-доступ» — той же формы, что рисует бот."""
    from awgbot.bot.callbacks import SetCB
    return SetCB(sec="fw", act="do", key=key, val=val).pack()


def hide_cb() -> str:
    from awgbot.bot.callbacks import HideCB
    return HideCB().pack()


class TerminalFirewall:
    """Договор модуля файервола для команды терминала: ответы — модуля, сообщения
    в чат о пробе — отсюда."""

    def __init__(self, fw: Firewall) -> None:
        self._fw = fw

    # ── чтение ──────────────────────────────────────────────────────────────
    def state(self) -> FwState:
        with _facts_refused():
            return self._fw.state()

    def preview(self, allow: Entries | None = None, filter: bool | None = None) -> Preview:
        with _facts_refused():
            return self._fw.preview(allow, filter)

    def trial(self) -> Trial | None:
        return self._fw.trial()

    def last(self) -> TrialEnd | None:
        return self._fw.last()

    def enabled(self) -> bool:
        return self._fw.enabled()

    def due(self) -> Moment | None:
        return self._fw.due()

    # ── действия ────────────────────────────────────────────────────────────
    def sync(self) -> Synced:
        with _facts_refused():
            return self._fw.sync()

    def enable(self) -> None:
        with _facts_refused():
            self._fw.enable()

    def disable(self, user: UserName = "") -> Off:
        with _facts_refused():
            off = self._fw.disable(user)
        if off.trial is not None:
            from awgbot.domain.notices import firewall as notes
            rec = self._record(off.trial)
            self._to_chat(notes.off_outcome(rec), rec)
        return off

    def allow_add(self, entries: Entries) -> Added:
        with _facts_refused():
            return self._fw.allow_add(entries)

    def open_ports_put(self, tcp: OpenPorts, udp: OpenPorts) -> None:
        self._fw.open_ports_put(tcp, udp)

    def allow_remove(self, entries: Entries, seconds: TrialSeconds | None = None, user: UserName = "") -> Removed:
        if self._fw.enabled():
            self._prior()                                # сужение при включённом фильтре — пробой
        with _facts_refused():
            got = self._fw.allow_remove(entries, seconds, user)
        if got.trial is None:
            return got
        return dataclasses.replace(got, trial=self._started(got.trial))

    def trial_start(self, allow: Entries, seconds: TrialSeconds, user: UserName = "") -> Trial:
        self._prior()
        with _facts_refused():
            got = self._fw.trial_start(allow, seconds, user)
        return self._started(got)

    def trial_attach(self, trial: TrialId, msg: int) -> bool:
        return self._fw.trial_attach(trial, msg)

    def confirm(self, trial: TrialId = 0) -> TrialEnd:
        with _facts_refused():
            end = self._fw.confirm(trial)
        self._outcome(end)                               # итог — в ответе: модуль закрыл его сообщённым
        return end

    def rollback(self, trial: TrialId = 0, user: UserName = "") -> RolledBack:
        rb = self._fw.rollback(trial, user)
        if rb.fresh:                                     # итог ещё не сообщался: проба кончилась этим вызовом
            self._outcome(rb.end)
        return rb

    def tick(self) -> list[TrialEnd]:
        return self._fw.tick()

    def told(self, trial: TrialId) -> bool:
        return self._fw.told(trial)

    def legacy_gate_retire(self) -> bool:
        return self._fw.legacy_gate_retire()

    # ── чат ─────────────────────────────────────────────────────────────────
    def _record(self, end: TrialEnd) -> dict[str, Any]:
        from awgbot.domain import fwtrial
        return fwtrial.record(self._fw, end)

    def _prior(self) -> None:
        """Прошлая проба кончилась, а такт о ней ещё не сказал: её итог — в чат до новой.
        Служба хоста не ответила, кончилась ли идущая, — отказ до начала новой."""
        from awgbot.domain.notices import firewall as notes
        from awgbot.domain.services import agentports_firewall as fwports
        with fwports.watch() as calls:
            ends = self._fw.tick()
        got = fwports.refused(calls)
        if got is not None:
            raise self._fw.refusal(got)
        if not ends:
            return
        end = ends[0]
        rec = self._record(end)
        self._fw.told(end.id)                            # итог сообщает этот вызов — такт его не повторит
        self._to_chat(notes.trial_outcome(end.outcome, rec), rec)

    def _started(self, trial: Trial) -> Trial:
        """Сообщение о начале пробы — сразу и само: правила могли отрезать именно этот SSH,
        а Telegram от него не зависит — оттуда пробу можно откатить, не дожидаясь срока."""
        from awgbot.domain.notices import firewall as notes
        from awgbot.infra import tgsend
        rec = self._fw.store.trial()
        if rec is None or int(rec.get("id") or 0) != trial.id:
            return trial                                 # пробу уже закрыли: сообщать не о чем
        msg = tgsend.post(notes.trial_started(rec), [(notes.CONFIRM_BUTTON, fw_cb("confirm", str(trial.id))),
                                                     (notes.ROLLBACK_BUTTON, fw_cb("rollback", str(trial.id))),
                                                     (notes.HIDE_BUTTON, hide_cb())])
        self._fw.trial_attach(trial.id, int(msg or 0))
        return dataclasses.replace(trial, msg=int(msg or 0))

    def _outcome(self, end: TrialEnd) -> None:
        from awgbot.domain.notices import firewall as notes
        rec = self._record(end)
        self._to_chat(notes.trial_outcome(end.outcome, rec), rec)

    @staticmethod
    def _to_chat(text: str, rec: dict[str, Any]) -> None:
        """Итог — новым сообщением со звуком (правка сообщения в Telegram беззвучна) и с одной
        кнопкой «Скрыть»; сообщение о начале пробы убирается — под ним не остаётся кнопки отката."""
        from awgbot.domain.notices import firewall as notes
        from awgbot.infra import tgsend
        tgsend.send(text, [(notes.HIDE_BUTTON, hide_cb())])
        tgsend.retire(int(rec.get("msg") or 0))


def terminal(services: Any) -> dict[str, object]:
    """Исполнители для терминала вместо модулей агента — сборке сокета. Модуля
    файервола в сборке нет (шлюз, гостевой экземпляр) — пусто."""
    fw = getattr(services.agent, "firewall", None)
    if fw is None:
        return {}
    from awgbot.domain.services import agentwire
    # соседи действий из чата (слово шлюзам, «SMB в туннеле», своя правка на подтверждение) — не у
    # терминала: его действия их и прежде не звали
    twin = Firewall(services.agent.kernel, clock=fw.clock, ports=dataclasses.replace(fw.p, around=None),
                    actor=agentwire.actor)
    return {"firewall": TerminalFirewall(twin)}
