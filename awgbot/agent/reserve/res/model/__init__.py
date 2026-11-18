"""model — ресурсы раздела «🛟 Резерв» для экранов: пара и связь, переезд, что можно начать кнопкой, строка главной,
журнал, кворум, DNS-запись, гостевой экземпляр, данные для переезда, РФ-доступ через второй сервер, аварийный код,
приглашение, страховка второго сервера.

Правило: ресурс — факты одного понятия пары; ничего не пишет; `None` у ресурса — пары нет. Вид на экран собирает
бот; ключей состояния, имён шагов автоматов, слов провода и готовых строк здесь нет. Пакет — три файла (порог 500
строк): `_pair.py`, `_move.py`, `_watch.py`; импорт — только отсюда.
"""
from __future__ import annotations

from awgbot.agent.reserve.res.model._move import (Can, Guest, Hosted, Inbound, Keep, KeepKind, MainLine, Move,
                                                  MoveStep, OpenBy, OutState, Outbound, PrimarySeen, Pult,
                                                  Reading, Summary, SummaryDot, SummaryVariant)
from awgbot.agent.reserve.res.model._pair import (Backing, DirWhy, Direction, GatewayLink, GuestGateway, InState,
                                                  LinkSeen, MoveKind, Pair, ReturnHold, Seen, Setup, SetupGateway,
                                                  Whose, ZoneLack)
from awgbot.agent.reserve.res.model._watch import (C9Wait, CandidateCount, Code, CodeBy, DnsFault, Follow, FollowWhy,
                                                   GatewayVoice, Invite, InviteRole, InviteState, Journal, JrnRole,
                                                   NoBackupWhy, Node, Package, PkgFault, Provider, Quorum, QuorumMine,
                                                   QuorumPeer, Record, Rf, SharedNet, ViewWord, Voter)

__all__ = ["Backing", "C9Wait", "Can", "CandidateCount", "Code", "CodeBy", "DirWhy", "Direction", "DnsFault", "Follow",
           "FollowWhy", "GatewayLink", "GatewayVoice", "Guest", "GuestGateway", "Hosted", "InState", "Inbound",
           "Invite", "InviteRole", "InviteState", "Journal", "JrnRole", "Keep", "KeepKind", "LinkSeen", "MainLine",
           "Move", "MoveKind", "MoveStep", "NoBackupWhy", "Node", "OpenBy", "OutState", "Outbound", "Package", "Pair",
           "PkgFault", "PrimarySeen", "Provider", "Pult", "Quorum", "QuorumMine", "QuorumPeer", "Reading",
           "Record", "ReturnHold", "Rf", "Seen", "Setup", "SetupGateway", "SharedNet", "Summary", "SummaryDot",
           "SummaryVariant", "ViewWord", "Voter", "Whose", "ZoneLack"]
