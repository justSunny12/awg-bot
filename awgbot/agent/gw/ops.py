"""ops.py — исполнение договора модуля gw: вопросы человеку на шлюзе, ответы на них,
восстановление обвязки, здоровье.

Над частями модуля: документ конфигурации (`cfg`: вопросы об аплинке,
администраторе и почте, приглашение сменить ключи линка), копия настроек на
сервере (`keep`), хост (`host`), монитор (`mon`). Ответ идёт тем же путём, что
ответ из чата бота шлюза: то же применение, ответ серверу на документ — в ту же
очередь `cfg_ack` (уходит первым словом сессии). Ответ называет отпечаток
серверного значения, которое человек видел: вопроса уже нет или сервер с тех
пор прислал другое — `stale`, ничего не тронуто.

Отвечать вправе только администратор шлюза (запись политики прав): этот
модуль не проверяет актора сам — его зовёт диспетчер после проверки или
экран бота шлюза, открытый только администратору.
"""
from __future__ import annotations

from typing import Final, cast, get_args

from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg.ops import Cfg
from awgbot.agent.gw.host.ops import Host
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.model import Answer, Binding, Health, MailPart, Print, Question, Repaired, Section
from awgbot.agent.gw.mon.ops import Mon
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.types import Moment

__all__ = ["Gw"]

_KEEP: Final = ("keep", "keep_dev", "keep_same")
_SECTIONS: Final[tuple[str, ...]] = get_args(Section)
_MAIL: Final[tuple[str, ...]] = get_args(MailPart)


class Gw:
    def __init__(self, *, clock: Clock, cfg: Cfg, keep: Keep | None, host: Host, mon: Mon) -> None:
        self.clock: Final = clock
        self._cfg: Final = cfg
        self._keep: Final = keep
        self._host: Final = host
        self._mon: Final = mon

    # ── договор ─────────────────────────────────────────────────────────────
    def questions(self) -> list[Question]:
        out: list[Question] = []
        for section in self._cfg.questions():
            q = self._question(section)
            if q is not None:
                out.append(q)
        return out

    def answer(self, section: Section, server_print: Print, accept: bool) -> Answer:
        q = self._question(section) if section in self._cfg.questions() else None
        if q is None or q.server_print != server_print:
            return Answer(state="stale", section=section, accepted=accept)
        if section == "link":
            # согласие на ключи — состояние перехода; серверу оно уходит ответом на
            # его приглашение (сервер повторяет его тем же номером в новой сессии)
            reply = self._cfg.rekey.answer(accept)
            return Answer(state="ok" if reply else "stale", section=section, accepted=accept)
        if section in _KEEP:
            return self._keep_answer(section, accept)
        got = self._cfg.answer(section, accept)
        if not got.get("ok"):
            return Answer(state="stale", section=section, accepted=accept)
        if got.get("busy"):
            # обвязка занята прогоном юнита — ничего не тронуто, вопрос остаётся
            why = str((got.get("note") or {}).get("why") or "")
            return Answer(state="busy", section=section, accepted=accept, why=why[:500])
        ack = self._cfg.answer_ack(got)
        if ack:
            self._cfg.ack_pending_put(ack)
        if got.get("failed"):
            return Answer(state="failed", section=section, accepted=accept, why=str(got["failed"])[:500])
        return Answer(state="ok", section=section, accepted=accept)

    def repair(self) -> Repaired:
        return self._host.repair()

    def health(self) -> Health:
        return self._mon.health()

    # ── вопрос в типах договора ─────────────────────────────────────────────
    def _question(self, section: str) -> Question | None:
        if section not in _SECTIONS:
            return None
        raw = self._cfg.question(section)
        if raw is None:
            return None
        name = cast(Section, raw.get("section") if raw.get("section") in _SECTIONS else section)
        if section == "link":
            fp = str(raw.get("fp") or "")
            return Question(section="link", server_print=fp, key_print=fp[:16], carries=bool(raw.get("carries")))
        if section in _KEEP:
            return self._keep_question(name, raw)
        server = str((self._cfg.wait().get(section) or {}).get("server") or "")
        if section == "uplink":
            return Question(section="uplink", server_print=server, key_print=str(raw.get("fp") or "")[:16],
                            device=str(raw.get("device") or "")[:8])
        if section == "admin":
            return Question(section="admin", server_print=server, adds=_bindings(raw.get("adds")),
                            drops=_bindings(raw.get("drops")))
        pending = self._cfg.pending().get("mail") or {}
        parts = cast(tuple[MailPart, ...], tuple(p for p in self._cfg.mail_parts(pending) if p in _MAIL))
        return Question(section="mail", server_print=server, mail=parts)

    def _keep_question(self, section: Section, raw: Rec) -> Question:
        ask = self._keep.ask() if self._keep is not None else {}
        return Question(section=section, server_print=str(ask.get("hash") or "")[:64],
                        keep_why=str(raw.get("why") or "")[:32], keep_other=bool(raw.get("other")),
                        keep_from=str(raw.get("from") or "")[:64], keep_at=self._moment(raw.get("at")),
                        keep_groups=tuple(str(g)[:32] for g in (raw.get("groups") or [])))

    def _keep_answer(self, section: Section, accept: bool) -> Answer:
        # свой блок серверу уходит ответом на его следующий hello: на прежний
        # отпечаток сервер спросит, и агент ответит своим без вопроса
        got = self._keep.answer(accept) if self._keep is not None else {}
        if not got.get("ok"):
            return Answer(state="stale", section=section, accepted=accept)
        if got.get("error"):
            return Answer(state="failed", section=section, accepted=accept, why=str(got["error"])[:500])
        return Answer(state="ok", section=section, accepted=accept)

    def _moment(self, raw: object) -> Moment | None:
        if not isinstance(raw, str) or not raw:
            return None
        try:
            return self.clock.moment(self.clock.parse(raw))
        except ValueError:
            return None


def _bindings(raw: object) -> tuple[Binding, ...]:
    items = raw if isinstance(raw, list) else []
    return tuple(Binding(subject=str(e.get("s") or "")[:20], handle=str(e.get("h") or "")[:32])
                 for e in items if isinstance(e, dict) and e.get("s"))
