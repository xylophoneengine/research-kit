"""How rk finds a program that it starts on Windows.

A file of its own below the hooks and the ledger, which both need it. It imports the
standard library only, and a hook loads it on Windows only.
"""

from __future__ import annotations

import os
from pathlib import PureWindowsPath


def exe(name: str) -> str:
    """The program `name` on Windows, '' without one: only <name>.exe in a full folder
    of PATH, or at the full path `name`. shutil.which looks in the current folder first,
    where a program came with the project, and takes a .bat or .cmd, whose arguments
    cmd.exe would read. The one search for all of rk that starts a program there."""
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        path: str = os.path.join(folder, f"{name}.exe")  # a full path drops `folder`
        # .root, not isabs: from Python 3.13 on isabs refuses Git Bash's /usr/bin
        if PureWindowsPath(folder).root and os.path.isfile(path):
            return path
    return ""
