"""ops.py — документ конфигурации с сервера AWG на шлюзе: применение по разделам, транзакция
env+link, вопросы человеку, токен бота шлюза; аплинк (`uplink.Uplink`) и смена
ключей линка (`rekey.Rekey`) — частями того же модуля.

Тела — функциями по частям (`_prints`, `_decide`, `_ask`, `_txn`, `_apply`,
`_token`); здесь — исполнитель с прежними именами для прежнего слоя (ответы —
прежние словари). Шаги, которые прежний слой даёт подменить на своём
экземпляре, тело зовёт портом `Svc`, а прежний метод с тем же именем — тело
модуля напрямую.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg import _apply, _ask, _decide, _id1, _prints, _token, _txn
from awgbot.agent.gw.cfg._ports import Guard, Host, Ports, Svc
from awgbot.agent.gw.cfg.rekey import Rekey
from awgbot.agent.gw.cfg.uplink import Uplink
from awgbot.agent.identity.api import Api as IdentityApi
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Emitter, LogEmitter

__all__ = ["Cfg", "Guard", "Host", "Ports", "Rekey", "Svc", "Uplink"]


class Cfg:
    def __init__(self, *, clock: Clock, ports: Ports, identity: IdentityApi | None = None,
                 events: Emitter | None = None) -> None:
        """`identity` — идентичность шлюза: кто его администратор (раздел `admin`
        новой формы). Сборка без неё (прежний объект, собранный отдельно от
        агента) раздела `admin` не знает. `events` — очередь событий установки: итог
        документа и итоги такта аплинка; у объекта без агента очереди нет — выпуск
        строкой журнала."""
        self.clock: Final = clock
        self.events: Final[Emitter] = events if events is not None else LogEmitter()
        self.p: Final = ports
        self.identity: Final = identity
        self.uplink: Final = Uplink(self)
        self.rekey: Final = Rekey(self)

    # ── форма канала ────────────────────────────────────────────────────────
    def spoken(self) -> bool:
        return _id1.spoken(self)

    def form(self) -> tuple[str, ...]:
        """Перечень разделов документа той формы, которой говорят стороны."""
        return _id1.names(self)

    def admin_print(self) -> str:
        return _id1.standing_print(self)

    # ── что стоит ───────────────────────────────────────────────────────────
    def link_conf(self) -> Any:
        return _prints.link_conf(self)

    def link_address(self) -> str:
        return _prints.link_address(self)

    def link_cidr(self) -> str:
        return _prints.link_cidr(self)

    def link_fixed(self) -> Rec:
        return _prints.link_fixed(self)

    def mail_print(self) -> str:
        return _prints.mail_print(self)

    def token_print(self) -> str:
        return _prints.token_print(self)

    def fingerprints(self) -> Rec:
        return _prints.fingerprints(self)

    # ── молча или вопрос ────────────────────────────────────────────────────
    def keep(self) -> Rec:
        return _decide.keep(self)

    def wait(self) -> Rec:
        return _decide.wait(self)

    def pending(self) -> Rec:
        return _decide.pending(self)

    def section_prints(self, section: str, value: Rec) -> tuple[str, str]:
        return _decide.section_prints(self, section, value)

    def decide(self, section: str, value: Rec) -> tuple[str, str]:
        return _decide.decide(self, section, value)

    def hold(self, section: str, value: Rec, server_print: str, gen: int, digest: str) -> None:
        _decide.hold(self, section, value, server_print, gen, digest)

    def release(self, section: str) -> None:
        _decide.release(self, section)

    def question_stale(self, section: str) -> bool:
        return _decide.question_stale(self, section)

    def drop_stale_questions(self) -> list[str]:
        return _decide.drop_stale_questions(self)

    def apply_mail(self, mail: Rec) -> Rec:
        return _decide.apply_mail(self, mail)

    def answer(self, section: str, accept: bool) -> Rec:
        return _decide.answer(self, section, accept)

    # ── очередь вопросов ────────────────────────────────────────────────────
    def questions(self) -> list[str]:
        return _ask.questions(self)

    def question(self, section: str) -> Rec | None:
        return _ask.question(self, section)

    def announce(self, *, again: bool) -> list[str]:
        return _ask.announce(self, again=again)

    def mail_differs(self, value: Rec) -> list[str]:
        return _ask.mail_differs(self, value)

    def mail_parts(self, value: Rec) -> list[str]:
        return _ask.mail_parts(self, value)

    # ── транзакция env + link ───────────────────────────────────────────────
    def env_changes(self, env: Rec) -> Rec:
        return _txn.env_changes(self, env)

    def link_changed(self, link_text: str) -> bool:
        return _txn.link_changed(self, link_text)

    def apply_env_link(self, env: Rec, link_text: str | None) -> Rec:
        return _txn.apply_env_link(self, env, link_text)

    def probe_link(self) -> tuple[bool, str]:
        return _txn.probe_link(self)

    def rollback(self, before_unit: Any, link_prev: bool, iface_nets: Any = ()) -> None:
        _txn.rollback(self, before_unit, link_prev, iface_nets)

    def tidy(self) -> None:
        _txn.tidy(self)

    # ── документ целиком и ответ ────────────────────────────────────────────
    def apply_cfg(self, msg: Rec) -> Rec:
        return _apply.apply_cfg(self, msg)

    @staticmethod
    def names(keys: Any) -> str:
        return _apply.names(keys)

    def mail_lines(self, note: Rec) -> list[str]:
        return _apply.mail_lines(self, note)

    def ack_pending_put(self, ack: Rec) -> None:
        _apply.ack_pending_put(self, ack)

    def ack_pending_get(self) -> Rec:
        return _apply.ack_pending_get(self)

    def ack_pending_clear(self) -> None:
        _apply.ack_pending_clear(self)

    @staticmethod
    def answer_ack(answer: Rec) -> Rec | None:
        return _apply.answer_ack(answer)

    # ── токен бота шлюза ────────────────────────────────────────────────────
    def token_apply(self, value: Rec) -> Rec:
        return _token.token_apply(self, value)

    def bot_apply(self, value: Rec) -> Rec:
        return _token.bot_apply(self, value)

    def bot_print(self) -> str:
        return _token.bot_print(self)

    def token_join_waits(self) -> bool:
        return _token.join_waits(self)

    def token_note_pending(self) -> bool:
        return _token.note_pending(self)

    def token_note_clear(self) -> None:
        _token.note_clear(self)
