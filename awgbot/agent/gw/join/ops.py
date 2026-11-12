"""ops.py — сопряжение со стороны агента шлюза: шлюз, подключённый командой, — код,
секреты, конец сопряжения.

Тела — функциями в `_body`; здесь — исполнитель с прежними именами для
прежнего слоя (ответы — прежние значения). Один объект на прежний объект
сервисов: поток канала (hello, join_eph, join_ok) и поток экрана видят одну
сессию сопряжения.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.join import _body
from awgbot.agent.gw.join._ports import Files, Ports, Session, Svc
from awgbot.agent.identity.api import Api as IdentityApi
from awgbot.agent.kernel.clock import Clock

__all__ = ["Files", "Join", "Ports", "Session", "Svc"]


class Join:
    def __init__(self, *, clock: Clock, ports: Ports, identity: IdentityApi | None = None) -> None:
        """`identity` — идентичность шлюза: в неё ответ сопряжения называет
        администратора. Сборка без неё (прежний объект, собранный отдельно от
        агента) ответ сопряжения не принимает."""
        self.clock: Final = clock
        self.p: Final = ports
        self.identity: Final = identity

    # ── файл сопряжения и файл хода ─────────────────────────────────────────
    def state(self) -> Rec:
        return self.p.files.read()

    def save(self, data: Rec) -> None:
        self.p.files.write(data)

    def status(self, **fields: Any) -> None:
        _body.status(self, **fields)

    def pairing(self) -> bool:
        return _body.pairing(self)

    def active(self) -> bool:
        """Агенту ещё нужен режим сопряжения (без Telegram): код не введён или
        после кода ещё не приехал токен бота шлюза."""
        return self.p.svc.join_state().get("state") in ("pairing", "accepted", "linked")

    # ── сессия сопряжения ───────────────────────────────────────────────────
    def hello(self) -> Rec:
        return _body.hello(self)

    def eph_in(self, msg: Rec) -> str:
        return _body.eph_in(self, msg)

    def next_open(self, msg: Rec) -> Rec:
        return _body.next_open(self, msg)

    def wrong_in(self, msg: Rec) -> None:
        _body.wrong_in(self, msg)

    def refused_in(self, msg: Rec) -> None:
        _body.refused_in(self, msg)

    def ok_in(self, msg: Rec) -> bool:
        return _body.ok_in(self, msg)

    # ── конец сопряжения ────────────────────────────────────────────────────
    def linked(self) -> None:
        _body.linked(self)

    def doc_applied(self) -> bool:
        """Первый документ новой формы применён на постоянных ключах: True —
        сопряжение доведено, агенту нужен перезапуск полным (с ботом или без)."""
        return _body.doc_applied(self)

    def finish_start(self, bot_username: str = "") -> bool:
        return _body.finish_start(self, bot_username)

    def done_pending(self) -> Rec:
        """Тело join_done серверу ({"id"}) — агент полный, сопряжение доведено;
        иначе пусто."""
        st = self.p.svc.join_state()
        return {"id": str(st.get("id") or "")} if st.get("state") == "done" and st.get("id") else {}

    def done_sent(self) -> None:
        _body.done_sent(self)

    def fresh_uplink(self) -> bool:
        """Правило `fresh` первого аплинка: агент подключён командой (код
        подтверждён) — вопрос задать негде, чата ещё нет."""
        return self.p.svc.join_state().get("state") in ("accepted", "linked")
