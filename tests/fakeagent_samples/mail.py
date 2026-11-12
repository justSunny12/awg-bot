"""Образцы модуля notify.mail: ящик не подключён, проверка прошла."""
from __future__ import annotations

from awgbot.agent.notify.mail import model as m

SAMPLES = {
    "box": None,
    "check": m.Checked(ok=True, why="", detail=""),
    "fallback_on": False,
    "forget": True,
    "last_check": m.CheckMark(state="none", at=None, detail=""),
    "put": m.Box(login="bot@example.org", imap_host="imap.example.org", imap_port=993, smtp_host="smtp.example.org",
                 smtp_port=465),
    "resume_tick": m.ResumeReport(read=0, resumed=0),
    "resume_where": m.ResumeWhere(enabled=False, address=""),
    "send": True,
    "send_test": True,
}
