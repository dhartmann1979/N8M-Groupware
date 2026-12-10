"""Radicale rights of N8 Mail (2.49): own collections like ``owner_only``, shared calendars by the permissions of mailshare.py.

Radicale loads this module by name (``[rights] type = n8m.davrights``). The dashboard sets :data:`HOOK` to a function
``(user, path) → permission letters``; without it the behaviour is exactly ``owner_only``.
"""
from __future__ import annotations

from typing import Callable, Optional

from radicale import pathutils, rights

HOOK: Optional[Callable[[str, str], str]] = None


def owner_only(user: str, path: str) -> str:
    if not user:
        return ""
    p = pathutils.strip_path(path)
    if not p:
        return "R"
    if user != p.split("/", maxsplit=1)[0]:
        return ""
    return "RW" if "/" not in p else "rw" if p.count("/") == 1 else ""


class Rights(rights.BaseRights):
    def authorization(self, user: str, user_groups: set, path: str) -> str:
        if not user:
            return ""
        own = owner_only(user, path)
        if own or HOOK is None:
            return own
        try:
            return HOOK(user, pathutils.strip_path(path)) or ""
        except Exception:  # noqa: BLE001 – a broken permission never opens anything
            return ""
