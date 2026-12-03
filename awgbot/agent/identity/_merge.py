"""_merge.py — шаг слияния восстанавливаемой копии у идентичности: кто администратор после копии с другой линии.

На той же линии основа — живая база: участники, привязки и коды — её, шага нет. На другой линии (живая
читается) администратор — текущий: копию мог принести и чужой сервер, а терминал и чат этого хоста
остаются за тем, кто им управляет. Роль — у участника результата, к которому привязан Telegram живого
администратора, кем бы он ни был в копии: и обычный пользователь со своим профилем становится
администратором, профиль остаётся его (так в 4.2.0: профиль с Telegram установки — профиль
администратора). Таких несколько — первым администратор копии, иначе первый по привязкам. Прочие
привязки Telegram живого переходят к нему, если их участник в результате — никто или администратор
(в копии); привязка у другого участника остаётся у него: такой участник держит свой профиль (участник
без роли живёт, пока жив его профиль — снятие профиля уводит и участника), и отнять привязку значило бы
отнять у человека его профиль. Привязки Telegram живого в результате нет ни у кого, но есть что
перенести — заводится участник. К администратору результата переходят привязки без Telegram
(`cli:root`), роль у прочих снимается. Telegram у живого нет вовсе (участник установки без чата) — роль
остаётся у администратора копии, к нему переходит только терминал; нет и его — заводится участник с
привязками без Telegram. Коды назначения администратора — живые: копия моложе суток несла бы
действующий код чужого сервера. Прочие коды (приглашения, передачи) — копии, их цели — строки копии.
Живого администратора нет (новый сервер до первого входа) — остаётся администратор копии, а коды
назначения администратора всё равно живые, есть на живой администратор или нет: код «первый» новой
установки остаётся в силе, код чужого сервера гаснет. Переносить некого — журнал перенумерации не пишется.

Другая линия, живая не читается: администратор — копии, терминал — к нему; коды назначения
администратора копии — прочь (живых не узнать, а код копии мог выдать чужой сервер).

Номер участника кладётся в журнал перенумерации: по нему модуль профилей находит профиль
администратора результата.
"""
from __future__ import annotations

from awgbot.agent.identity.store import Row, Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.merging import Merging
from awgbot.agent.kernel.wholedb import Ro

TELEGRAM = "telegram"
ROOT = ("cli", "root")


def _unreadable(store: Store, clock: Clock) -> None:
    keep = store.admin()
    with store.tx():
        store.claim_drop_admin()
        if keep is None:
            return
        got = store.binding(*ROOT)
        if got is None:
            store.bind(keep, *ROOT, clock.moment())
        elif store.owner(*ROOT) != keep:
            store.binding_put(keep, got)


def _owner(store: Store, b: Row) -> int | None:
    return store.owner(str(b["provider"]), str(b["subject"]))


def _takes(store: Store, b: Row) -> bool:
    owner = _owner(store, b)
    return owner is None or "admin" in store.roles(owner)


def _live_codes(store: Store, live: Ro) -> None:
    """Коды назначения администратора копии — прочь, живые — на место; в транзакции вызывающего."""
    store.claim_drop_admin()
    for c in Store.other_admin_claims(live):
        store.claim_put(str(c["code_sha256"]), "admin", None, str(c["mode"]), c["expires_at"],
                        str(c["created_by"]), str(c["created_at"]))


def step(store: Store, m: Merging, clock: Clock) -> None:
    if m.same:
        return
    if m.other is None:
        _unreadable(store, clock)
        return
    live = Store.other_admin(m.other)
    if live is None:
        with store.tx():
            _live_codes(store, m.other)
        return
    old = int(live["id"])
    binds = Store.other_bindings(m.other, old)
    keep = store.admin()
    tg = [b for b in binds if b["provider"] == TELEGRAM]
    rest = [b for b in binds if b["provider"] != TELEGRAM]
    held = [o for b in tg if (o := _owner(store, b)) is not None]
    found = next((o for o in held if "admin" in store.roles(o)), held[0] if held else None)
    # своя привязка администратора результата тоже пишется заново — колонками живой, как у прочих переходящих
    chats = [b for b in tg if _takes(store, b) or (found is not None and _owner(store, b) == found)]
    with store.tx():
        if found is not None:
            target, born = found, False
        elif keep is not None and not chats:
            target, born = keep, False
        else:
            target, born = store.participant_new(str(live["created_at"]), str(live["name"])), True
        for b in chats + rest:
            store.binding_put(target, b)
        store.admin_only(target)
        _live_codes(store, m.other)
    m.ids.put("participant", "live", old, target, born=born)


__all__ = ["step"]
