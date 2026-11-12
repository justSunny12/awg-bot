"""admin.py — администратор и администратор второго сервера: кто несёт роль и
какие у него привязки.

Все функции зовутся внутри транзакции записи исполнителя: решение по
прочитанному здесь же и записывается.
"""
from __future__ import annotations

import logging
from typing import Callable

from awgbot.agent.identity import rows
from awgbot.agent.identity.model import (ADMIN_EXISTS, BINDINGS_FULL, NO_ADMIN, TELEGRAM_MAX, AdminMode, Binding,
                                         BindingRef, Claimed, Participant)
from awgbot.agent.identity.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import invalid

log = logging.getLogger("awgbot.agent")

# есть ли у участника профиль — знает модуль профилей; не названо — «может быть»
Profiled = Callable[[int], bool]
# какими привязками пара называет администратора второго сервера сейчас — знает модуль пары
PeerNamed = Callable[[], list[BindingRef]]

ROOT = ("cli", "root")


def appointed(store: Store, admin: int | None) -> bool:
    """Назначен — у участника с ролью есть привязка Telegram: до него можно достучаться."""
    return admin is not None and store.telegram_count(admin) > 0


def _new_admin(store: Store, clock: Clock) -> int:
    """Участник с ролью `admin`; терминал сервера — ему, если терминал ничей:
    root установки и есть её первый администратор."""
    at = clock.moment()
    pid = store.participant_new(at)
    store.grant(pid, "admin")
    if not store.subject_taken(*ROOT):
        store.bind(pid, *ROOT, at)
    return pid


def _peer_only(store: Store, pid: int, profiled: Profiled | None) -> bool:
    """Участник здесь — только администратор второго сервера: одна эта роль и профиля нет.
    Не знаем, есть ли профиль, — не он: перенос привязки унёс бы у человека вход в профиль."""
    return store.roles(pid) == ["peer_admin"] and profiled is not None and not profiled(pid)


def claim(store: Store, clock: Clock, subject: str, mode: AdminMode, profiled: Profiled | None = None) -> Claimed:
    """Код администратора от `telegram:<subject>`. Аккаунт участника, который здесь только
    администратор второго сервера, — не чужой: это тот же человек, и он становится одним
    участником — администратором, роль второго сервера переходит к нему же."""
    admin = store.holder("admin")
    named = appointed(store, admin)
    if mode == "first" and named:
        raise rows.failed(ADMIN_EXISTS)
    if mode != "first" and not named:
        raise rows.failed(NO_ADMIN)
    bound = store.owner("telegram", subject)
    peer = None
    if bound is not None and bound != admin:
        if not _peer_only(store, bound, profiled):
            raise rows.bound_elsewhere(bound)
        peer = bound
    elif bound is not None:
        # Аккаунт уже у администратора. «Добавить» ничего не меняет; «заменить» — это «оставить
        # только этот»: прочие его привязки Telegram снимаются, как при коде с нового аккаунта.
        gone: list[Binding] = []
        if mode == "replace":
            gone = [b for b in rows.bindings(store, bound) if b.provider == "telegram" and b.subject != subject]
            for b in gone:
                store.unbind(b.provider, b.subject)
            log.info("администратор: кодом (%s) оставлена одна привязка Telegram, снято прежних — %d", mode, len(gone))
        return Claimed(purpose="admin", participant=bound, fresh=False, target=None, dropped=gone)
    if mode != "replace" and admin is not None and store.telegram_count(admin) >= TELEGRAM_MAX:
        raise rows.failed(BINDINGS_FULL)
    fresh = admin is None
    pid = _new_admin(store, clock) if admin is None else admin
    dropped: list[Binding] = []
    if mode == "replace":
        dropped = [b for b in rows.bindings(store, pid) if b.provider == "telegram"]
        for b in dropped:
            store.unbind(b.provider, b.subject)
    if peer is not None:
        store.unbind("telegram", subject)
    store.bind(pid, "telegram", subject, clock.moment())
    if peer is not None:
        # Названный парой аккаунт теперь у администратора: роль второго сервера — его (тот же
        # человек), участник, бывший только этой ролью, уходит вместе с прочими привязками от
        # пары — рядом с человеком, у которого здесь есть роль, слово пары аккаунтов не заводит.
        store.grant(pid, "peer_admin")
        _leave(store, peer, profiled)
        log.info("администратор: аккаунт администратора второго сервера принят кодом (%s)", mode)
    log.info("администратор: привязка Telegram добавлена кодом (%s), снято прежних — %d", mode, len(dropped))
    return Claimed(purpose="admin", participant=pid, fresh=fresh, target=None, dropped=dropped)


def _refs(bindings: list[BindingRef]) -> list[BindingRef]:
    """Названные привязки без повторов. Ключ API назвать нельзя: его привязка
    появляется только с выпуском ключа, вместе с хэшем секрета."""
    out: list[BindingRef] = []
    seen: set[tuple[str, str]] = set()
    for i, ref in enumerate(bindings):
        if ref.provider == "apikey":
            raise invalid(f"$.bindings[{i}].provider", "not_listed")
        if (ref.provider, ref.subject) not in seen:
            seen.add((ref.provider, ref.subject))
            out.append(ref)
    return out


def _telegram(refs: list[BindingRef]) -> int:
    return sum(1 for r in refs if r.provider == "telegram")


def put(store: Store, clock: Clock, bindings: list[BindingRef]) -> Participant:
    """Администратор без кода: названные привязки — его, прочие его Telegram — сняты."""
    refs = _refs(bindings)
    if _telegram(refs) > TELEGRAM_MAX:
        raise rows.failed(BINDINGS_FULL)
    admin = store.holder("admin")
    for ref in refs:
        owner = store.owner(ref.provider, ref.subject)
        if owner is not None and owner != admin:
            raise rows.bound_elsewhere(owner)
    pid = _new_admin(store, clock) if admin is None else admin
    named = {(r.provider, r.subject) for r in refs}
    for b in rows.bindings(store, pid):
        if b.provider == "telegram" and (b.provider, b.subject) not in named:
            store.unbind(b.provider, b.subject)
    at = clock.moment()
    for ref in refs:
        if store.owner(ref.provider, ref.subject) is None:
            store.bind(pid, ref.provider, ref.subject, at, label=ref.label, handle=ref.handle)
    log.info("администратор назван без кода: участник %d, привязок Telegram — %d", pid, store.telegram_count(pid))
    return rows.must(store, pid)


def _keeper(store: Store, pid: int, profiled: Profiled | None) -> bool:
    """Участник, чьих привязок слово пары не трогает: у него здесь свой профиль или роль
    администратора этого сервера. Не знаем, есть ли профиль, — считаем, что есть: снятая
    привязка унесла бы у человека вход в его профиль."""
    return "admin" in store.roles(pid) or profiled is None or profiled(pid)


def peer_put(store: Store, clock: Clock, bindings: list[BindingRef], profiled: Profiled | None) -> Participant | None:
    """Администратор второго сервера по слову пары. Все проверки — до первой записи:
    отказ не оставляет следа и внутри чужой транзакции.

    Слово пары меняет только роль, а не права человека здесь. Аккаунт, названный парой и
    принадлежащий участнику со своим профилем или с ролью администратора этого сервера, даёт
    роль этому участнику (тот же человек), пока пара называет хоть один его аккаунт; его
    привязок слово не дописывает и не снимает. Прочие названные аккаунты, которых здесь нет,
    тогда не заводятся вовсе: участника «только с этой ролью» рядом с ним нет (роль у одного
    участника), а дописанный человеку чужой аккаунт получил бы все его права здесь."""
    refs = _refs(bindings)
    for i, ref in enumerate(refs):
        # Пара называет только аккаунты Telegram: терминал и ключи API — местные, и названный
        # `cli:root` отдал бы роль администратора второго сервера здешнему root.
        if ref.provider != "telegram":
            raise invalid(f"$.bindings[{i}].provider", "not_listed")
    if _telegram(refs) > TELEGRAM_MAX:
        raise rows.failed(BINDINGS_FULL)
    prev = store.holder("peer_admin")
    if not refs:
        if prev is not None:
            _leave(store, prev, profiled)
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
            _leave(store, prev, profiled)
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
        _leave(store, prev, profiled)
    return rows.must(store, pid)


def _leave(store: Store, pid: int, profiled: Profiled | None) -> None:
    """Роль `peer_admin` снята; участник без ролей и без профиля убирается. Не
    знаем, есть ли профиль, — остаётся: уборка унесла бы владельца профиля."""
    store.ungrant(pid, "peer_admin")
    if not store.roles(pid) and profiled is not None and not profiled(pid):
        store.participant_drop(pid)
