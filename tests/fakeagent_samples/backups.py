"""Образцы модуля backups: копии шифруются, шлюзов нет, восстановления не идёт."""
from __future__ import annotations

from awgbot.agent.backups import model as m
from tests.fakeagent import MOMENT, fill, pipe_with

FP = "DUMMYFPRINT1"
PLAN = fill(m.RestorePlan, created_at=MOMENT)

SAMPLES = {
    "copy_delivered": None,
    "event_mark": None,
    "event_tick": [],
    "inspect": lambda blob, filename: m.Inspection(fp=FP, created_at=MOMENT, plan=PLAN),
    "mail": "box@example.org",
    "make": fill(m.Made, names=["awg-bot-backup.tar.gz.enc"], made_at=MOMENT, caption=fill(m.Caption)),
    "make_delivered": None,
    "merge_return": fill(m.MergeReport),
    "missed_told": None,
    "monthly": [],
    "open": lambda name: pipe_with(b"DUMMY"),
    "phrase_set": None,
    "restore_done": None,
    "restore_drop": None,
    "restore_prepare": fill(m.Prepared, created_at=MOMENT),
    "restore_ready": fill(m.RestoreReady, file=True),
    "restore_start": None,
    "restore_wait_hello": [],
    "restore_wait_start": [],
    "restore_wait_tick": [],
    "state": fill(m.BackupsState, encryption=True),
}
