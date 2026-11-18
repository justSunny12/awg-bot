"""peer.py — администратор второго сервера пары: кто несёт роль `peer_admin` и какие у него привязки.

Все функции зовутся внутри транзакции записи исполнителя: решение по прочитанному здесь же и
записывается. Есть ли у участника профиль, знает модуль профилей (порт `Profiled`).
"""
from __future__ import annotations

from awgbot.agent.identity import rows
from awgbot.agent.identity.api import Profiled
from awgbot.agent.identity.model import TELEGRAM_MAX, BindingRef, Participant
from awgbot.agent.identity.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import invalid


def refs_of(bindings: list[BindingRef]) -> list[BindingRef]:
    """Названные привязки без повторов, в порядке перечня."""
    out: list[BindingRef] = []
    seen: set[tuple[str, str]] = set()
    for ref in bindings:
        if (ref.provider, ref.subject) not in seen:
            seen.add((ref.provider, ref.subject))
            out.append(ref)
    return out


def telegram(refs: list[BindingRef]) -> int:
    return sum(1 for r in refs if r.provider == "telegram")


def peer_only(store: Store, pid: int, profiled: Profiled) -> bool:
    """Участник здесь — только администратор второго сервера: одна эта роль и профиля нет."""
    return store.roles(pid) == ["peer_admin"] and not profiled(pid)


def _keeper(store: Store, pid: int, profiled: Profiled) -> bool:
    """Участник, чьих привязок слово пары не трогает: у него здесь свой профиль или роль
    администратора этого сервера."""
    return "admin" in store.roles(pid) or profiled(pid)


def put(store: Store, clock: Clock, bindings: list[BindingRef], profiled: Profiled) -> Participant | None:
    """Администратор второго сервера по слову пары. Все проверки — до первой записи: отказ не
    оставляет следа и внутри чужой транзакции.

    Слово пары меняет только роль, а не права человека здесь. Аккаунт, названный парой и
    принадлежащий участнику со своим профилем или с ролью администратора этого сервера, даёт роль
    этому участнику (тот же человек), пока пара называет хоть один его аккаунт; его привязок слово
    не дописывает и не снимает. Прочие названные аккаунты, которых здесь нет, тогда не заводятся
    вовсе: участника «только с этой ролью» рядом с ним нет (роль у одного участника), а дописанный
    человеку чужой аккаунт получил бы все его права здесь."""
    refs = refs_of(bindings)
    for i, ref in enumerate(refs):
        # Пара называет только аккаунты Telegram: терминал — местный, и названный `cli:root`
        # отдал бы роль администратора второго сервера здешнему root.
        if ref.provider != "telegram":
            raise invalid(f"$.bindings[{i}].provider", "not_listed")
    if telegram(refs) > TELEGRAM_MAX:
        raise rows.full()
    prev = store.holder("peer_admin")
    if not refs:
        if prev is not None:
            leave(store, prev, profiled)
        return None
    owners: list[int] = []
    for ref in refs:
        owner = store.owner(ref.provider, ref.subject)
        if owner is not None and owner not in owners:
            owners.append(owner)
    if len(owners) > 1:
        raise rows.bound_elsewhere(owners[1])            # один человек — один участник: двух не склеить
    pid = owners[0] if owners else None
    if pid is not None and _keeper(store, pid, profiled):
        store.grant(pid, "peer_admin")
        if prev is not None and prev != pid:
            leave(store, prev, profiled)
        return rows.must(store, pid)
    # Участник без своего профиля и без роли администратора здесь — только администратор второго
    # сервера: его привязки Telegram — ровно названные (аккаунт, который вторая сторона больше не
    # называет, роли не держит).
    fresh = [r for r in refs if store.owner(r.provider, r.subject) is None]
    named = {(r.provider, r.subject) for r in refs}
    stale = [b for b in rows.bindings(store, pid) if b.provider == "telegram" and (b.provider, b.subject) not in named] \
        if pid is not None else []
    at = clock.moment()
    if pid is None:
        pid = store.participant_new(at)
    for b in stale:
        store.unbind(b.provider, b.subject)
    for ref in fresh:
        store.bind(pid, ref.provider, ref.subject, at, label=ref.label, handle=ref.handle)
    store.grant(pid, "peer_admin")
    if prev is not None and prev != pid:
        leave(store, prev, profiled)
    return rows.must(store, pid)


def leave(store: Store, pid: int, profiled: Profiled) -> None:
    """Роль `peer_admin` снята; участник без ролей и без профиля убирается."""
    store.ungrant(pid, "peer_admin")
    if not store.roles(pid) and not profiled(pid):
        store.participant_drop(pid)
