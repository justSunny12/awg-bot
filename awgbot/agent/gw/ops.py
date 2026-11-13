"""ops.py — исполнение договора модуля gw: вопросы человеку на шлюзе, ответы на них,
восстановление обвязки, здоровье; экраны бота шлюза (снимок панели, SSH-доступ,
VPN-транзит и свои списки, что шлюз знает о сервере, команда обновления,
перезапуск AWG) — над частями модуля, виды — `_views`.

Над частями модуля: документ конфигурации (`cfg`: вопросы об аплинке,
администраторе и почте, приглашение сменить ключи линка), копия настроек на
сервере (`keep`), хост (`host`), монитор (`mon`). Ответ идёт тем же путём, что
ответ из чата бота шлюза: то же применение, ответ серверу на документ — в ту же
очередь `cfg_ack`. Отправку сразу (`relay`) ведёт процесс шлюза, где живёт
клиент канала: сессия открыта — ответ уходит сейчас, как из чата; нет —
остаётся в очереди и уходит первым словом новой сессии. Ответ называет отпечаток
серверного значения, которое человек видел: вопроса уже нет или сервер с тех
пор прислал другое — `stale`, ничего не тронуто.

Отвечать вправе только администратор шлюза (запись политики прав): этот
модуль не проверяет актора сам — его зовёт диспетчер после проверки или
экран бота шлюза, открытый только администратору.
"""
from __future__ import annotations

from typing import Final, Protocol, TypeVar, cast, get_args

from awgbot.agent.gw import _views
from awgbot.agent.gw._kit import Rec
from awgbot.agent.gw.cfg.ops import Cfg
from awgbot.agent.gw.host.ops import Host
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.lan.ops import Lan
from awgbot.agent.gw.model import (OFF, Answer, Binding, Channel, Done, Health, LanCmd, LanResult, Link, MailPart,
                                   OwnItem, OwnState, Print, Question, Repaired, Router, Section, SshScreen, Status,
                                   SyncTail, UpdPanel)
from awgbot.agent.gw.mon.ops import Mon
from awgbot.agent.gw.own.ops import Own
from awgbot.agent.gw.report.ops import Report
from awgbot.agent.gw.ssh.ops import Ssh
from awgbot.agent.gw.upd.ops import Upd
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port

__all__ = ["Gw", "Relay"]

_KEEP: Final = ("keep", "keep_dev", "keep_same")
_SECTIONS: Final[tuple[str, ...]] = get_args(Section)
_MAIL: Final[tuple[str, ...]] = get_args(MailPart)


class Relay(Protocol):
    """Отправка серверу сразу после ответа или восстановления — то же, что делает
    экран бота шлюза после своего ответа. Зовётся из потока исполнителя, не ждёт
    отправки и не бросает: сессии нет — уйдёт с новой, как и без этого порта."""

    def cfg_ack(self) -> None:
        """В очереди `cfg_ack` новый ответ на документ."""

    def link_ack(self, reply: Rec) -> None:
        """Ответ на приглашение сменить ключи линка (тело `link_ack`)."""

    def keep_push(self) -> None:
        """Ответ на копию настроек принят — свой блок серверу."""

    def repaired(self) -> None:
        """Обвязка переставлена — снимок серверу сейчас, а не тактом."""

    def snapshot(self) -> None:
        """Число ждущих событий сменилось (показ в терминале) — дельта снимка серверу сейчас."""

    def own_changed(self) -> bool:
        """Правка своих списков из чата: сверка файлов сейчас — под тем же замком, что
        сверка канала, — и правки серверу, если сессия открыта (нет — уйдут при
        подключении). Ждёт сверки (не отправки); True — сверка нашла новые правки."""

    def online(self) -> bool:
        """Сессия канала с сервером открыта сейчас."""


class Marks(Protocol):
    """Отметка «диалог администратора с ботом шлюза доказан» (`attn`)."""

    def mark(self, account: int) -> bool: ...


class Gw:
    def __init__(self, *, clock: Clock, cfg: Cfg, keep: Keep | None, host: Host, mon: Mon,
                 relay: Relay | None = None, ssh: Ssh | None = None, lan: Lan | None = None,
                 own: Own | None = None, report: Report | None = None, upd: Upd | None = None,
                 attn: Marks | None = None) -> None:
        """`ssh`, `lan`, `own`, `report`, `upd` — части для экранов бота шлюза
        (SSH-доступ, VPN-транзит, свои списки, что шлюз знает о сервере, команда
        обновления); части нет — её операции отказывают `failed{why: off}`, строка
        обновления пуста. `attn` — отметка диалога администратора с ботом шлюза; нет —
        отметка не пишется."""
        self.clock: Final = clock
        self._cfg: Final = cfg
        self._keep: Final = keep
        self._host: Final = host
        self._mon: Final = mon
        self._relay: Final = relay
        self._ssh: Final = ssh
        self._lan: Final = lan
        self._own: Final = own
        self._report: Final = report
        self._upd: Final = upd
        self._attn: Final = attn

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
            if reply and self._relay is not None:
                self._relay.link_ack(reply)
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
            if self._relay is not None:
                self._relay.cfg_ack()
        if got.get("failed"):
            # аплинк, который не встал: как кончилось и почему не вернулся прежний — итогу в чате
            fail = got.get("note") or {}
            return Answer(state="failed", section=section, accepted=accept, why=str(got["failed"])[:500],
                          how=str(fail.get("how") or "")[:32], back_why=str(fail.get("back_why") or "")[:500])
        # принято и записано, а проверка после применения не прошла (почта сохранена, вход не вышел):
        # решено — но человеку у терминала это говорится, как в чате бота шлюза
        note = got.get("note") or {}
        warn = str(note.get("why") or "") if accept and note.get("state") == "fail" else ""
        return Answer(state="ok", section=section, accepted=accept, why=warn[:500])

    def question_drop_stale(self, section: Section) -> bool:
        """Как прежний экран перед ответом: стоящее поменяли руками — вопрос снят без памятки."""
        if not self._cfg.question_stale(section):
            return False
        self._cfg.release(section)
        return True

    def admin_mark(self, account: int) -> bool:
        return self._attn.mark(int(account)) if self._attn is not None else False

    def repair(self) -> Repaired:
        done = self._host.repair()
        if self._relay is not None:
            self._relay.repaired()                       # как после «🚑 Восстановить»: и при неудаче
        return done

    def health(self) -> Health:
        return self._mon.health()

    # ── экраны бота шлюза ───────────────────────────────────────────────────
    def status(self, fresh: bool = False) -> Status:
        return _views.status(self._mon.panel_status(fresh))

    def ssh_screen(self) -> SshScreen:
        return _views.ssh_screen(_part(self._ssh).screen())

    def ssh_allow(self) -> list[str]:
        return _part(self._ssh).allow_current()

    def ssh_port_busy(self, port: Port) -> str:
        return _part(self._ssh).port_busy(int(port))

    def ssh_port_change(self, port: Port) -> Port:
        return Port(_part(self._ssh).port_change(int(port)))

    def ssh_allow_add(self, raw: str) -> list[str]:
        return _part(self._ssh).allow_add(raw)

    def ssh_allow_remove(self, entry: str) -> list[str]:
        return _part(self._ssh).allow_remove(entry)

    def ssh_filter_put(self, on: bool) -> None:
        ssh = _part(self._ssh)
        if on:
            ssh.filter_on()
        else:
            ssh.filter_off()

    def lan(self) -> list[OwnItem]:
        return _views.own_items(_part(self._lan).lan_own_lists())

    def router(self) -> Router:
        net, addr = _part(self._lan).lan_router_params()
        return Router(net=str(net or ""), addr=str(addr or ""))

    def own(self) -> OwnState:
        info, _checks = _part(self._own).own_status()
        return _views.own_state(info)

    def link(self) -> Link:
        r = _part(self._report)
        return Link(server_bot=dict(r.link_server_bot()), standby_known=r.link_standby_known(),
                    slot_name=r.link_slot_name(), lan_virtual=list(r.lan_virtual()),
                    carries_traffic=bool(r.carries_traffic()))

    def channel(self) -> Channel:
        """Как прежний вид канала у панели: роль — только при открытой сессии; отправки
        сразу (клиента канала) в сборке нет — сессии нет."""
        online = self._relay is not None and self._relay.online()
        report = _part(self._report)
        role = ""
        if online:
            try:
                role = report.link_role()
            except Exception:                            # noqa: BLE001 — не прочитана: роль не говорим, как прежде
                role = ""
        return Channel(online=online, role=role)

    def upd_panel(self) -> UpdPanel:
        if self._upd is None:
            return UpdPanel(state="")                    # команды обновления в сборке нет — строки нет
        upd = self._upd.panel()
        if upd.get("state") != "failed":
            return _views.upd_panel(upd, {})
        return _views.upd_panel(upd, _part(self._report).link_server_bot())

    def lan_domains(self, cmd: LanCmd, domains: list[str]) -> LanResult:
        ok, out = _part(self._lan).lan_domains(cmd, list(domains))
        return LanResult(ok=bool(ok), out=str(out))

    def own_sync(self) -> SyncTail:
        """Хвост итога правки — только когда он правда: синхронизация выключена или
        новых правок нет — хвоста нет; сервер сказал, что другого шлюза нет, — тоже
        (сверка и отправка при этом идут: канон своих списков хранит сервер и раздаст
        его шлюзу, который подключат позже); иначе — уйдёт сейчас или при связи.
        Изменилось ли что-то, решает сверка файлов, а не слова вывода скрипта."""
        own, report = _part(self._own), _part(self._report)
        if not own.own_active():
            return ""
        changed = self._relay.own_changed() if self._relay is not None else own.own_reconcile()
        if report.link_standby_known() is False or not changed:
            return ""
        return "online" if self._relay is not None and self._relay.online() else "offline"

    def restart_awg(self) -> Done:
        ok, detail = self._host.restart_awg()
        return Done(ok=bool(ok), detail=str(detail))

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
        if self._relay is not None:
            self._relay.keep_push()
        return Answer(state="ok", section=section, accepted=accept)

    def _moment(self, raw: object) -> Moment | None:
        if not isinstance(raw, str) or not raw:
            return None
        try:
            return self.clock.moment(self.clock.parse(raw))
        except ValueError:
            return None


_P = TypeVar("_P")


def _part(part: _P | None) -> _P:
    """Часть шлюза для операции экрана; в сборке её нет — `failed{why: off}`."""
    if part is None:
        raise ApiError("failed", {"why": OFF})
    return part


def _bindings(raw: object) -> tuple[Binding, ...]:
    items = raw if isinstance(raw, list) else []
    return tuple(Binding(subject=str(e.get("s") or "")[:20], handle=str(e.get("h") or "")[:32])
                 for e in items if isinstance(e, dict) and e.get("s"))
