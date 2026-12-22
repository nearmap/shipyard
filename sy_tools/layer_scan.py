"""Read one scalar setting off the raw config layers, for a hook that runs on every tool call.

Importing `sy_tools.config` and resolving through it costs several interpreter starts. A setting that every
layer spells the same way, or that only the shipped defaults name, needs neither.
"""

from __future__ import annotations

# Nothing beyond what the interpreter has loaded at start: every import here is paid on every tool call.
import os

CONFIG_DIRNAME = ".shipyard"
CONFIG_FILENAME = "config.json"
LOCAL_FILENAME = "config.local.json"
ROOT_POINTERS = ("SHIPYARD_CONFIG_ROOT", "CLAUDE_PROJECT_DIR")
"""The variables naming the consuming repository, first set wins; `config.repo_root` reads the same tuple."""


def agreed(key: str) -> str | None:
    """The JSON scalar every candidate layer gives `key` (a path's last component), or None to resolve instead.

    The candidates are the shipped defaults, the user-global layer, and both repository layers of every
    directory from the session's up to `/`. That set holds whichever checkout root `config.repo_root` finds, so
    one spelling across all of it is the resolved value. An unreadable layer, or one that could spell the key
    with a `\\u` escape, answers None.
    """
    spelled: set[str] = set()
    try:
        for path in _candidates():
            try:
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
            except (FileNotFoundError, NotADirectoryError):
                continue
            if "\\u" in text:
                return None
            for rest in text.split(f'"{key}"')[1:]:
                value = rest.lstrip(" \t\r\n:")
                end = next((i for i, ch in enumerate(value) if ch in ",}] \t\r\n"), len(value))
                spelled.add(value[:end])
    except (OSError, UnicodeDecodeError):
        return None
    return spelled.pop() if len(spelled) == 1 else None


def _candidates() -> list[str]:
    plugin = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    directory = os.path.realpath(next(filter(None, map(os.environ.get, ROOT_POINTERS)), None) or os.getcwd())
    paths = [
        os.path.join(plugin, "config", "defaults.json"),
        os.path.join(os.path.expanduser("~"), CONFIG_DIRNAME, CONFIG_FILENAME),
    ]
    while True:
        paths += [os.path.join(directory, CONFIG_DIRNAME, name) for name in (CONFIG_FILENAME, LOCAL_FILENAME)]
        parent = os.path.dirname(directory)
        if parent == directory:
            return paths
        directory = parent
