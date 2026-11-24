"""linkacts.py — исполнитель действий автомата `pair` над линком пары (`Host(op=LinkAct)`): снятие линка, новые ключи
к `pair_ok` и само слово, перевод линка на новые ключи, ключи из конверта у принявшего.

Служба хоста — вне транзакции. Отказ шага (`LinkRefused`) — исход `effect:link{ok=False, code}`; служба хоста не
ответила (`HostRefused`: «не узнать») — исключение уходит движку: исхода нет, действие повторится. Что делать с
отказом, решает таблица: исполнитель событий автомату от себя не шлёт (кроме записи пары у принявшего — она идёт
одной фиксацией с ключами переезда и ролью, а ключи линка к этому мигу уже стоят).

Слово `pair_ok` отдаёт этот исполнитель, а не итог перехода: в конверте ключи линка, а итог перехода лежит в очереди
действий до исполнения и секретов сопряжения не несёт. Ключи к `pair_ok` живут в памяти сопряжения; повторная просьба
тела при тех же ключах (их открытый ключ записан в `Invitation.rekey`) новых не выпускает — то же тело под ключом
сопряжения нынешней сессии.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Final, cast

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair._ctx import Ctx, key_bytes
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.reserve.pair.facts import OBF_KEYS, awg_params, own_descriptor
from awgbot.agent.reserve.pair.memory import Live
from awgbot.agent.reserve.pair.model import (EV_LINK, LinkAct, LinkDone, LinkOp, LinkRekey, LinkRekeyStage,
                                             LinkRollback, Linked)
from awgbot.agent.wire import sas
from awgbot.agent.wire.pair.pairing import PairOkBox, pack_pair_ok
from awgbot.agent.wire.pair.words import AwgParam, PairOk
from awgbot.core.link.model import Obf, PairKeys, PairLink

log = logging.getLogger("awgbot.agent.reserve")

NO_MEMORY: Final = "no_memory"           # памяти сопряжения нет (перезапуск, другая сессия): шаг делать не из чего
NO_PSK: Final = "arg_missing"            # служба хоста не отдала общий ключ: конверт `pair_ok` не собрать


def done(op: LinkOp, refused: LinkRefused | None = None, *, pub: str = "") -> Event:
    if refused is None:
        return Event(EV_LINK, LinkDone(op=op, ok=True, pub=pub))
    return Event(EV_LINK, LinkDone(op=op, ok=False, code=refused.code[:64], detail=refused.detail))


def box_obf(params: tuple[AwgParam, ...]) -> Obf:
    """Обфускация из конверта `pair_ok` — в форму конфига; параметра не хватает — `LinkRefused("arg_shape")`."""
    got = {p.key: p.value for p in params}
    try:
        return Obf(**{k: got[k] for k in OBF_KEYS})
    except KeyError as e:
        raise LinkRefused("arg_shape", str(e.args[0])) from None


class LinkActs:
    def __init__(self, c: Ctx) -> None:
        self._c = c

    def execute(self, op: LinkAct, key: str) -> Event:
        if isinstance(op, LinkRollback):
            return self._rollback(op.link)
        if isinstance(op, LinkRekeyStage):
            return self._rekey_stage()
        if isinstance(op, LinkRekey):
            return self._rekey(op.step)
        return self._peer_put()

    # ── снятие линка ─────────────────────────────────────────────────────────
    def _rollback(self, link: PairLink) -> Event:
        """Снимается линк, названный действием: к этому мигу строки пары и приглашения может уже не быть, а процесс
        мог перезапуститься — по нынешнему состоянию и настройкам свой линк не узнать."""
        c = self._c
        try:
            c.host.rollback(link)
        except LinkRefused as e:
            log.warning("резерв: линк пары не снят: %s", e.code)
            return done("rollback", e)
        c.fw()                                            # карантин линка больше не нужен
        return done("rollback")

    # ── пригласивший: ключи к `pair_ok` и само слово ─────────────────────────
    def _rekey_stage(self) -> Event:
        c = self._c
        row = c.row()
        inv = c.invitation(row)
        live = c.memory.of(inv.id) if inv is not None else None
        if inv is None or inv.role != "inviter" or row.state != "accepted" or live is None or not live.kp:
            return done("rekey_stage", LinkRefused(NO_MEMORY))
        keys = live.staged
        same = keys is not None and (inv.rekey is None or inv.rekey.pub == key_bytes(keys.self_pub).hex())
        if keys is None or not same:
            try:
                keys = c.host.rekey_stage(c.link()).keys
            except LinkRefused as e:
                log.warning("резерв: новые ключи линка пары не выпущены: %s", e.code)
                return done("rekey_stage", e)
            if keys is None or keys.psk is None:
                return done("rekey_stage", LinkRefused(NO_PSK))
            live = self._keep(live, keys)
        if not c.say(self.pair_ok(live, keys)):
            # сессии сопряжения сейчас нет: принявший переподключится тем же разовым ключом и попросит тело снова
            log.info("резерв: сопряжение — pair_ok не отдан, сессии нет")
        return done("rekey_stage", pub=key_bytes(keys.self_pub).hex())

    def _keep(self, live: Live, keys: PairKeys) -> Live:
        """Ключи к `pair_ok` — в память нынешнего приглашения (её могла сменить новая сессия: ключи переживают её)."""
        now = self._c.memory.of(live.id) or live
        kept = replace(now, staged=keys)
        self._c.memory.put(kept)
        return kept

    def pair_ok(self, live: Live, keys: PairKeys) -> PairOk:
        c = self._c
        assert keys.psk is not None
        box = PairOkBox(psk=keys.psk, priv=keys.peer_priv, peer_pub=keys.self_pub, obf=awg_params(keys.obf),
                        admin=tuple(own_descriptor(c.identity)), self_host=str(c.configs.own_host()),
                        line=c.reader.line())
        return PairOk(sealed=sas.seal(live.kp, cast("dict[str, sas.Json]", pack_pair_ok(box))))

    # ── пригласивший: линк на новые ключи ────────────────────────────────────
    def _rekey(self, step: str) -> Event:
        c = self._c
        try:
            c.host.rekey(c.link(), step)
        except LinkRefused as e:
            log.warning("резерв: смена ключей линка пары (%s) не прошла: %s", step, e.code)
            return done("rekey", e)
        if step == "commit":
            c.fw()                                        # штампа приглашения в конфиге больше нет — карантин снят
        return done("rekey")

    # ── принявший: ключи линка из конверта, затем пара ───────────────────────
    def _peer_put(self) -> Event:
        """Отказ шага и «памяти сопряжения нет» — исходом: приглашение закрывает правило таблицы, не исполнитель.
        Удачный шаг ставит пару сам, одной фиксацией вокруг перехода: ключи и описатель администратора — в памяти
        сопряжения, в исход и строку автомата они не идут. Срыв фиксации — исключение: движок повторит шаг (те же
        ключи встают повторно без вреда)."""
        c = self._c
        row = c.row()
        inv = c.invitation(row)
        live = c.memory.of(inv.id) if inv is not None else None
        box = live.accept if live is not None else None
        j = live.joining if live is not None else None
        link = c.invite_link(inv, row) if inv is not None else None
        if (inv is None or inv.role != "acceptor" or row.state != "connected" or box is None or j is None
                or link is None):
            return done("peer_put", LinkRefused(NO_MEMORY))
        try:
            c.host.peer_put(link, box.priv, box.peer_pub, box.psk, box_obf(box.obf))
        except LinkRefused as e:
            log.warning("резерв: ключи линка пары из pair_ok не встали: %s", e.code)
            return done("peer_put", e)
        linked = Linked(peer=inv.peer, host=box.self_host or j.host, bot=inv.peer_bot, version=inv.peer_version,
                        line=inv.peer_line, peer_port=j.port)
        try:
            rid = c.link_pair(role="acceptor", kind="word:accept_commit", linked=linked, descriptor=list(box.admin),
                              cidr=j.cidr)
        finally:
            c.settle()
        if not rid:
            log.warning("резерв: сопряжение — пара не записана (переход не лёг)")
        return done("peer_put")


__all__ = ["LinkActs", "NO_MEMORY", "NO_PSK", "box_obf", "done"]
