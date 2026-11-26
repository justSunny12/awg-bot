"""
tools/apikey.py — `awg-bot apikey issue <профиль> | revoke <id> | list`: ключи API.

Ключ API — доступ к агенту от имени владельца профиля для программ: с ним
вызывают операции агента, как он сам вызвал бы их из бота. Выпускает и
отзывает ключи только терминал сервера. Входа, принимающего вызовы по ключу,
у агента пока нет: сокет агента пускает только терминал (`cli`).

  issue <профиль>   выпустить ключ владельцу профиля (профиль — номером или
                    точным именем); ключ печатается один раз: в базе — только
                    хэш секрета, показать его снова нельзя
  revoke <id>       отозвать ключ: вызовы с ним больше не принимаются, запись
                    о нём остаётся
  list              все ключи, отозванные тоже, новые первыми
"""
from __future__ import annotations

import sys

from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import NO_PARTICIPANT, Key
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.proto.errors import RemoteError
from tools._timeutil import timeutil
from awgbot.render.timeutil.fmt import fmt_date_yy, fmt_dt_ui
from tools import agentcli

USAGE = "usage: awg-bot apikey issue <профиль> | revoke <id> | list"
PAGE = 200


class _Stop(Exception):
    """Отказ команды словами (агент ответил, а дальше идти незачем)."""


def _profiles(users: users_api.Api) -> list[Profile]:
    out: list[Profile] = []
    after = 0
    while True:
        page = users.list(after, PAGE)
        out.extend(page.items)
        if page.next is None:
            return out
        after = page.next


def _owners(users: users_api.Api) -> dict[int, Profile]:
    """Участник → его профиль (обычный раньше держателя: у участника он главный)."""
    out: dict[int, Profile] = {}
    for p in _profiles(users):
        if p.participant is not None and (p.participant not in out or p.kind == "owner"):
            out[p.participant] = p
    return out


def _whose(owners: dict[int, Profile], participant: int) -> str:
    p = owners.get(participant)
    return f"профиля {p.name}" if p is not None else f"участника {participant}"


def _find(users: users_api.Api, ask: str) -> Profile:
    if ask.isdigit():
        try:
            return users.get(int(ask))
        except RemoteError as e:
            if e.name == "failed" and e.data.get("why") == NO_PROFILE:
                raise _Stop(f"профиля с номером {ask} нет") from None
            raise
    found = [p for p in _profiles(users) if p.name == ask]
    if not found:
        raise _Stop(f"профиля {ask} нет — назови его точным именем или номером")
    if len(found) > 1:
        raise _Stop(f"профилей с именем {ask} несколько — назови номером: "
                    + ", ".join(str(p.id) for p in found))
    return found[0]


def _issue(link: agentcli.Keyed, ask: str) -> None:
    users = agentcli.users(link)
    profile = _find(users, ask)
    if profile.participant is None:
        raise _Stop(f"у профиля {profile.name} ещё нет владельца — приглашение не предъявлено")
    try:
        issued = agentcli.identity(link).apikey_issue(profile.participant)
    except RemoteError as e:
        if e.name == "failed" and e.data.get("why") == NO_PARTICIPANT:
            raise _Stop(f"у профиля {profile.name} больше нет владельца — ключ не выпущен") from None
        raise
    print(f"Ключ API для профиля {profile.name}:")
    print(issued.key)
    print("Показан один раз — сохрани его сейчас")


def _key(ident: identity_api.Api, kid: str) -> Key | None:
    return next((k for k in ident.apikey_list() if k.id == kid), None)


def _revoke(link: agentcli.Keyed, kid: str) -> None:
    ident = agentcli.identity(link)
    key = _key(ident, kid)
    if key is None or key.revoked_at is not None:
        raise _Stop(f"ключа {kid} нет или он уже отозван")
    whose = _whose(_owners(agentcli.users(link)), key.participant)
    if not ident.apikey_revoke(kid):
        raise _Stop(f"ключа {kid} нет или он уже отозван")
    print(f"Ключ {kid} {whose} отозван — вызовы с ним больше не принимаются")


def _line(key: Key, owners: dict[int, Profile]) -> str:
    p = owners.get(key.participant)
    parts = [key.id, f"профиль {p.name}" if p is not None else f"участник {key.participant}",
             f"выпущен {fmt_date_yy(timeutil.parse_iso(key.created_at))}"]
    if key.last_used_at:
        parts.append(f"последний вызов {fmt_dt_ui(timeutil.parse_iso(key.last_used_at), year=True, label=False)}")
    if key.revoked_at:
        parts.append(f"отозван {fmt_date_yy(timeutil.parse_iso(key.revoked_at))}")
    return " · ".join(parts)


def _list(link: agentcli.Keyed) -> None:
    keys = agentcli.identity(link).apikey_list()
    if not keys:
        print("ключей API нет")
        return
    owners = _owners(agentcli.users(link))
    for key in keys:
        print(_line(key, owners))


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    verb = args[0] if args else ""
    if not ((verb in ("issue", "revoke") and len(args) == 2) or (verb == "list" and len(args) == 1)):
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    op = f"identity.apikey_{verb}"
    try:
        link = caller if caller is not None else agentcli.connect()
        if verb == "issue":
            _issue(link, args[1])
        elif verb == "revoke":
            _revoke(link, args[1])
        else:
            _list(link)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except _Stop as e:
        agentcli.say(str(e))
        return agentcli.RC_REFUSED
    except RemoteError as e:
        agentcli.say(agentcli.refusal(op, e))
        return agentcli.RC_REFUSED
    return agentcli.RC_OK


if __name__ == "__main__":
    sys.exit(main())
