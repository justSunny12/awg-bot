"""moving.py — можно ли сейчас начать переезд: экраны, которые его предлагают, говорят причину заранее, а не отказом; и
что можно назвать новому интерфейсу — порт и подсеть. Форму подсети и частный диапазон бот проверяет сам, до агента;
занята ли она, решает подъём. И какие отказы внеочередного опроса трафика перед планом завершения не мешают читать
план: он судит, кто переехал, по отметкам последнего опроса, а сам их не освежает."""
from __future__ import annotations

import ipaddress
from typing import Final

from awgbot.agent.migration.model import Generation, MigrationState
from awgbot.bot import errors
from awgbot.bot.inputs import parse_uint
from awgbot.bot.settings.section import Bad
from awgbot.proto.errors import RemoteError
from awgbot.render import migration as words
from awgbot.render.settings import move

# отказы опроса перед планом, после которых план читается по прежним отметкам
_SILENT: frozenset[errors.Kind] = frozenset({"host", "host_busy", "timeout"})
PRIVATE: Final = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def blocked(state: MigrationState, generation: Generation | None) -> str:
    """Причина простым текстом; пусто — можно. `generation` не прочиталось (`None`) — переезд, начатый сменой ядра,
    назван просто идущим."""
    if state.stage == "running":
        aim = None if generation is None else generation.aim
        return words.blocked("generation", int(aim)) if aim else words.blocked("running")
    if state.stage != "off":
        return words.blocked(state.stage)
    return words.blocked("restart") if state.restart is not None else ""


def port(text: str) -> int:
    got = parse_uint(text, 1, 65535)
    if got is None:
        raise Bad(move.BAD_PORT)
    return got


def subnet(text: str) -> str:
    """Первые три октета частной /24: «10.20.30.0/24», «10.20.30.0», «10.20.30/24» и «10.20.30» — одно и то же."""
    word = text.removesuffix("/24")
    octets = word.split(".")
    if len(octets) == 4 and octets[3] == "0":
        octets = octets[:3]
    if len(octets) != 3 or not all(o.isascii() and o.isdigit() and len(o) <= 3 and int(o) <= 255 for o in octets):
        raise Bad(move.BAD_SUBNET)
    prefix = ".".join(str(int(o)) for o in octets)
    net = ipaddress.IPv4Network(f"{prefix}.0/24")
    if not any(net.subnet_of(p) for p in PRIVATE):
        raise Bad(move.NOT_PRIVATE)
    return prefix


def quiet(e: RemoteError) -> None:
    """Опрос перед планом не удался: служба хоста молчит или не уложилась — план по прежним отметкам, показать есть
    что; иной отказ — наружу."""
    kind = errors.kind_of(e)
    if kind not in _SILENT:
        raise e
    errors.note(e, kind)


__all__ = ["PRIVATE", "blocked", "port", "quiet", "subnet"]
