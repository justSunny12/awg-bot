"""broadcast.py — объявление администратора: профили-кандидаты, адресаты и план продления — чтения у агента.

Тексты и клавиатуры объявления читают профиль по прежним именам полей (`id`, `name`, `tg_id`,
`status`, `effective_period_end`), продление — по прежним именам плана (`client`, `old_end`,
`new_end`, `from_now`, `unlimited`). Виды здесь собираются из ответов агента и отдают те же
значения под теми же именами, поэтому текст печатает прежние байты.

Обходы агента. Экран — два обхода: перечень профилей (номера кандидатов до него не знать), затем
одна пачка — владельцы кандидатов с привязками, сроки их подписок и, если экран спрашивает,
адресаты отмеченного набора и план продления.

Адрес человека — номер Telegram. Агент отдаёт участников с привязками (`users.recipients`), какую
привязку сделать адресом, решает бот: первую привязку Telegram, как прежде (её же видел прежний
слой номером аккаунта профиля). Участник без привязки Telegram адреса не получает.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Iterable, Sequence

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.subscription.model import DaysPlan, Sub
from awgbot.agent.users.model import Profile, Recipient
from awgbot.common import config
from awgbot.proto.frame import MAX_BATCH
from awgbot.render import timeutil

PAGE: Final = 200               # профилей за одно чтение перечня
SET_MAX: Final = 1000           # профилей в одном вопросе набором (предел договора)
_CHAT: Final = "telegram"       # поставщик, чья привязка — адрес объявления
# сортировка как у прежней выборки (`ORDER BY name COLLATE NOCASE`): без учёта регистра только латиница
_NOCASE: Final = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


@dataclass(frozen=True)
class Target:
    """Профиль-кандидат полями с прежними именами (см. шапку)."""
    id: int
    name: str
    tg_id: int | None                     # адрес владельца; нет — приглашение не принято
    status: str                           # active / expired
    effective_period_end: str | None      # конец периода (на открытой приостановке — сохранённый)


@dataclass(frozen=True)
class Extension:
    """Что даст продление одному профилю — прежними именами плана."""
    client: Target
    old_end: datetime | None = None
    new_end: datetime | None = None
    from_now: bool = False

    @property
    def unlimited(self) -> bool:
        return self.new_end is None


@dataclass(frozen=True)
class Look:
    """Что экран объявления узнал за обход: все кандидаты и, если спрошены, адресаты и план."""
    targets: list[Target]                 # профили-владельцы, кроме администратора, — по имени
    recipients: list[Recipient] = field(default_factory=list)
    plan: list[Extension] = field(default_factory=list)

    def candidates(self, extend: bool = False) -> list[Target]:
        """Кого показать в выборе: с продлением — только активировавших доступ (остальным
        доставлять некуда)."""
        return [c for c in self.targets if c.tg_id] if extend else list(self.targets)

    def selected(self, sel: Iterable[int]) -> list[Target]:
        """Отмеченные — в порядке списка; профиль без адреса (приглашение не принято) в превью
        и отчёте не назван: в число адресатов он и так не входит."""
        marked = {int(x) for x in sel}
        return [c for c in self.targets if c.id in marked and c.tg_id]

    def _addresses(self, holders: bool) -> set[int]:
        """Адреса адресатов набора (`holders` — только держателей устройств) без аккаунта
        администратора: он сам отправитель."""
        found = {address(r.bindings) for r in self.recipients if r.holds or not holders}
        return {a for a in found if a is not None and a != config.ADMIN_ID}

    def tg_ids(self) -> list[int]:
        """Адреса набора — каждый один раз: человек бывает и владельцем, и держателем чужого
        устройства, а доставка ему одна."""
        return sorted(self._addresses(False))

    def friends(self) -> bool:
        """Среди адресатов есть держатели устройств этих профилей (кроме администратора)."""
        return bool(self._addresses(True))


def address(bindings: Sequence[BindingRef]) -> int | None:
    """Номер Telegram участника — по первой его привязке Telegram; нет — `None`."""
    chat = next((b for b in bindings if b.provider == _CHAT), None)
    return int(chat.subject) if chat is not None and chat.subject.isdigit() else None


async def bot_name(bot: Any) -> str:
    """Имя бота для ссылок на профили — его же сборка процесса берёт у Bot API (ответ запомнен)."""
    me = await bot.me()
    return str(me.username or "")


def _parts(items: Sequence[Any], size: int) -> list[list[Any]]:
    return [list(items[i:i + size]) for i in range(0, len(items), size)]


async def _owners(agent: Any) -> list[Profile]:
    """Профили-владельцы, кроме служебного и администратора, — всем перечнем."""
    out: list[Profile] = []
    after = 0
    while True:
        page = await agent.users.list(after, PAGE)
        out += [p for p in page.items if p.kind == "owner" and not p.admin and not p.service]
        if page.next is None:
            return out
        after = int(page.next)


def _end(sub: Sub) -> str | None:
    pause = sub.pause
    if pause is not None and pause.mode == "admin_open" and pause.saved_end:
        return str(pause.saved_end)
    return None if sub.end is None else str(sub.end)


def _merged(groups: Iterable[list[Recipient]]) -> list[Recipient]:
    """Ответы по частям набора — одним перечнем: участник, попавший в несколько частей, один."""
    seen: dict[int, Recipient] = {}
    for group in groups:
        for r in group:
            had = seen.get(int(r.participant))
            seen[int(r.participant)] = r if had is None else Recipient(
                participant=had.participant, owns=sorted(set(had.owns) | set(r.owns)), holds=had.holds or r.holds,
                bindings=had.bindings)
    return [seen[k] for k in sorted(seen)]


def _moment(value: str | None) -> datetime | None:
    return timeutil.parse_iso(value) if value else None


def _extension(p: DaysPlan, client: Target) -> Extension:
    if p.unlimited:
        return Extension(client)
    return Extension(client, _moment(p.old_end), _moment(p.new_end), from_now=bool(p.from_now))


async def _targets(agent: Any, calls: list[Any]) -> tuple[list[Target], list[Any]]:
    """Кандидаты (перечень профилей, затем в одной пачке с `calls` — их владельцы и сроки) и
    ответы `calls`."""
    owners = await _owners(agent)
    ids = [int(p.id) for p in owners]
    own_calls: list[Any] = [agent.users.recipients.call(part, True) for part in _parts(ids, SET_MAX)]
    own_calls += [agent.subscription.get.call(i) for i in ids]
    got = await _batched(agent, own_calls + calls)
    n_own = len(own_calls) - len(ids)
    own = _merged(got[:n_own])
    subs: list[Sub] = got[n_own:len(own_calls)]
    address_of = {pid: address(r.bindings) for r in own for pid in r.owns}
    targets = [Target(id=int(p.id), name=p.name, tg_id=address_of.get(int(p.id)), status=str(s.status),
                      effective_period_end=_end(s)) for p, s in zip(owners, subs, strict=True)]
    targets.sort(key=lambda c: (c.name.translate(_NOCASE), c.id))
    return targets, got[len(own_calls):]


async def _batched(agent: Any, calls: list[Any]) -> list[Any]:
    got: list[Any] = []
    for chunk in _parts(calls, MAX_BATCH):
        got += await agent.batch(*chunk)
    return got


async def look(agent: Any, sel: Iterable[int] = (), *, owners_only: bool = False, days: int | None = None,
               known: list[Target] | None = None) -> Look:
    """Кандидаты и, для непустого `sel`, адресаты набора (`owners_only` — только владельцы) и, если
    названы `days`, план продления набора на столько дней (см. шапку: два обхода). `known` —
    кандидаты, уже прочитанные этим нажатием: тогда обход один — только о наборе."""
    marked = sorted({int(x) for x in sel})
    asked = [agent.users.recipients.call(part, owners_only) for part in _parts(marked, SET_MAX)]
    planned = ([agent.subscription.days_plan.call(part, days) for part in _parts(marked, SET_MAX)]
               if days is not None else [])
    if known is None:
        targets, rest = await _targets(agent, asked + planned)
    else:
        targets, rest = list(known), await _batched(agent, asked + planned)
    by_id = {c.id: c for c in targets}
    plan_rows: list[DaysPlan] = [p for part in rest[len(asked):] for p in part]
    # агент отдаёт план по имени профиля; частей больше одной — тот же порядок поверх всех
    plan_rows.sort(key=lambda p: by_id[int(p.profile)].name.lower() if int(p.profile) in by_id else "")
    plan = [_extension(p, by_id[int(p.profile)]) for p in plan_rows if int(p.profile) in by_id]
    return Look(targets=targets, recipients=_merged(rest[:len(asked)]), plan=plan)


__all__ = ["Extension", "Look", "PAGE", "SET_MAX", "Target", "address", "bot_name", "look"]
