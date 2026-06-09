#!/usr/bin/env python
"""Generate play.py — the single-file, gist-runnable bundle — from the modules.

`play.py` is a BUILD ARTIFACT. The canonical source is the modular set:
game.py / netdb.py / ui.py / ai.py / personas.py / campaign.py / tron.py.
After editing those, run:

    uv run python build_play.py

to regenerate play.py. The bundler:
  - concatenates the modules (minus their docstrings + imports),
  - drops every `if __name__ == "__main__"` guard except tron.py's (a mid-bundle
    guard would fire immediately, and only tron's main() is the real entry),
  - flattens tron.py's `netdb.`/`ui.`/`campaign.` and campaign.py's `ui.`
    references (everything lives in one module),
  - inlines the InstantDB credentials from .env (with env-var override),
  - prepends a PEP 723 header so `uv run <url>` works with zero setup.

Because of the flatten, module-qualified names must not appear in strings or
comments of tron.py/campaign.py (e.g. avoid the literal text "campaign." there).
"""

from __future__ import annotations

import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
MODULES = ["game.py", "netdb.py", "ui.py", "ai.py", "personas.py", "campaign.py", "tron.py"]

HEADER = '''# /// script
# requires-python = ">=3.10"
# dependencies = ["instantdb>=1.0.44"]
# ///
"""Terminal Tron — light-cycles, single-file edition (multiplayer + campaign).

GENERATED FILE — do not edit by hand. Built from game.py / netdb.py / ui.py /
ai.py / personas.py / campaign.py / tron.py by build_play.py. Run
`uv run python build_play.py` to regenerate.

Run it straight from a gist with zero setup:

    uv run https://gist.githubusercontent.com/<you>/<id>/raw/play.py

⚠️  The InstantDB admin token below bypasses ALL permissions — anyone who has
    this file can read/write/delete the whole app. Use a THROWAWAY app for the
    gist. Override at runtime with INSTANT_APP_ID / INSTANT_APP_ADMIN_TOKEN.
"""

from __future__ import annotations

import asyncio
import curses
import locale
import math
import os
import random
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from instantdb import AsyncInstant, Instant, id

# --- Credentials (inlined from .env; env vars win if set) ---------------------
APP_ID = os.environ.get("INSTANT_APP_ID", "{APP_ID}")
ADMIN_TOKEN = os.environ.get("INSTANT_APP_ADMIN_TOKEN", "{ADMIN_TOKEN}")
'''


def read_env() -> tuple[str, str]:
    appid = token = ""
    path = os.path.join(HERE, ".env")
    if os.path.exists(path):
        for raw in open(path, encoding="utf-8"):
            s = raw.strip()
            if s.startswith("INSTANT_APP_ID="):
                appid = s.split("=", 1)[1].strip()
            elif s.startswith("INSTANT_APP_ADMIN_TOKEN="):
                token = s.split("=", 1)[1].strip()
    return appid, token


def strip_module(src: str, keep_main: bool = False) -> str:
    """Drop the module docstring, __future__/imports, any load_dotenv() call,
    and (unless keep_main) the `if __name__ == "__main__"` guard."""
    lines = src.split("\n")
    i, n = 0, len(lines)
    while i < n and lines[i].strip() == "":
        i += 1
    # leading module docstring
    if i < n and (lines[i].lstrip().startswith('"""') or lines[i].lstrip().startswith("'''")):
        q = '"""' if '"""' in lines[i] else "'''"
        if lines[i].count(q) >= 2:
            i += 1
        else:
            i += 1
            while i < n and q not in lines[i]:
                i += 1
            i += 1

    out: list[str] = []
    in_paren_import = False
    in_main_guard = False
    for line in lines[i:]:
        if in_main_guard:
            if line.strip() == "" or line.startswith((" ", "\t")):
                continue
            in_main_guard = False  # dedented past the guard body
        if in_paren_import:
            if ")" in line:
                in_paren_import = False
            continue
        if not keep_main and line.startswith("if __name__"):
            in_main_guard = True
            continue
        if re.match(r"^(import |from )\S", line):
            if line.startswith("from") and "(" in line and ")" not in line:
                in_paren_import = True
            continue
        if line.strip().startswith("load_dotenv()"):
            continue
        out.append(line)
    return "\n".join(out).strip("\n")


def inline_creds(body: str) -> str:
    body = re.sub(r"\bAsyncInstant\(\)", "AsyncInstant(app_id=APP_ID, admin_token=ADMIN_TOKEN)", body)
    body = re.sub(r"\bInstant\(\)", "Instant(app_id=APP_ID, admin_token=ADMIN_TOKEN)", body)
    return body


def build() -> str:
    appid, token = read_env()
    if not appid or not token:
        print("  WARNING: .env has no creds; play.py will need env-var overrides.")
    parts = [HEADER.format(APP_ID=appid, ADMIN_TOKEN=token)]
    for mod in MODULES:
        body = strip_module(open(os.path.join(HERE, mod), encoding="utf-8").read(),
                            keep_main=(mod == "tron.py"))
        if mod == "tron.py":
            body = re.sub(r"\b(netdb|ui|campaign)\.", "", body)
        elif mod == "campaign.py":
            body = re.sub(r"\bui\.", "", body)
        body = inline_creds(body)
        banner = f"# {'=' * 30} from {mod} {'=' * 30}"
        parts.append(f"\n\n{banner}\n\n{body}")
    return "\n".join(parts).rstrip() + "\n"


if __name__ == "__main__":
    out = build()
    with open(os.path.join(HERE, "play.py"), "w", encoding="utf-8") as f:
        f.write(out)
    print(f"  wrote play.py ({out.count(chr(10)) + 1} lines)")
