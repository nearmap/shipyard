"""Takes out of a text what belongs to one machine, one person or one account, before the text leaves the machine.

It reads credentials first, then web addresses, which stay but for a login or an e-mail address in them, then the rest.
An address ends early rather than late: a mark taken for a part of it would hide what is behind.

Not caught: a password that is a plain word in prose, behind a colon or behind a one-letter option; in an address, one
with a space or behind a host and its port; a token of no known shape with no name beside it; the bare name of a person
or customer; a path or an id inside a web address; the later words of a folder such as `my old notes` outside quotes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
import functools
from pathlib import Path
import re

from . import secrets
from .ship_metrics import SCHEMA_ID as METRICS_ID

Scrub = Callable[[str], str]
"""A text without the credentials this process holds."""


@dataclass(frozen=True)
class Places:
    """The names that belong to this machine, for `clean`."""

    repo: tuple[str, ...] = ()
    """Checkouts of the repository: a path below one becomes relative."""
    scratch: tuple[str, ...] = ()
    """Folders for working files: of a path below one, the file's name stays."""
    private: tuple[str, ...] = ()
    """Any other folder a path must not show."""
    ids: tuple[str, ...] = ()
    """Session ids."""
    accounts: tuple[str, ...] = ()
    """Worker account names."""

    @property
    def for_branch(self) -> Places:
        """What a branch's name is cleaned with: one that holds an account's name still has to name the branch."""
        return replace(self, accounts=())


CREDENTIAL = "(credential)"
LOCAL_PATH = "(local path)"
_EMAIL = "(e-mail address)"
_SESSION = "(session id)"
_ID = "(id)"
_ACCOUNT = "(account)"
_FAR = "(only on the first machine)"
_MARKER = r"(?:credential|local path|e-mail address|session id|id|account|only on the first machine)\)"
"""How each of them goes on behind its bracket: a second pass must not take one for a part of anything."""


# --- Credentials ------------------------------------------------------------------------------------------------------

_ENDS = r"\ue000\s\"'`<>\u00ab\u00bb\u200b-\u200f\u2013-\u202f\u2190-\u21ff\u3000-\u303f\ufeff\uff00-\uff20"
"""What prose puts beside a value or a path, and what neither holds."""
_NEW = r"(?:(?<=\\[nrt])|(?<=\\u[0-9A-Fa-f]{4}))"
"""Behind a written `\\n` or `\\u0022`, which are no part of what follows."""
_NOT_NEW = r"(?!(?<=\\)(?:[nrt]|u[0-9A-Fa-f]{4}))"
"""Not at the letter of such a one."""
_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY(?: BLOCK)?-----(?:.*?-----END [A-Z ]{0,60}-----|.*)", re.DOTALL
)
"""A private key, up to its end or, where that is missing, up to the end of the text."""
_NAME = r"(?!(?:[a-z]{1,20}\d{0,3}|\d{1,3})(?:[_-](?:[a-z]{1,20}\d{0,3}|\d{1,3})){1,20}(?![\w-]))"
"""Not at small words with `_` between them: a test such as `npm_install_uses_the_lockfile` opens like a token.

The bounds keep the search short where one such opening follows another.
"""
_TOKEN = re.compile(
    rf"(?:(?<![A-Za-z0-9])|{_NEW})(?:"
    rf"g(?:h[opsur]_{_NAME}\w{{16,}}|l(?:pat|rt|dt)-[\w-]{{10,}})"
    rf"|(?:hf|npm|shp(?:at|ca|pa|ss)|dop_v1|lin_api|[sr]k_(?:live|test))_{_NAME}\w{{16,}}"
    rf"|[a-z]{{2,8}}_pat_{_NAME}[\w-]{{16,}}"
    rf"|whsec_{_NAME}[\w+/]{{16,}}=*"
    r"|(?:xox[a-z]|xapp)-[\w-]{10,}|sk-(?=[\w-]{0,80}\d)[\w-]{20,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|AT[AC]TT[\w=-]{20,}|AGE-SECRET-KEY-\w{20,}"
    r"|\d{8,10}:AA[\w-]{30,}|pypi-Ag[\w-]{20,}|(?:SG|ya29)\.[\w.-]{20,}|eyJ[\w-]{10,}\.[\w-]{10,}(?:\.[\w-]*)?"
    r"|(?P<sent>(?:[Bb]earer|[Bb]asic)\s(?=\S{0,200}\d)[\w.~+/=-]{16,}"
    r"|[Cc]ookie:\s?(?=[\w.-]{1,80}=)(?:=\"(?=[^\s\"]{16,}\")|[^\n\"'`\\(])+))",
    re.ASCII,
)
"""What the usual vendors' tokens look like, and a cookie. A name beside the value finds the others."""
_PART = re.compile(
    r"(?<![\w-])((?:-[uU]|-[fgikLNsSv]{1,8}u(?=[ =\"'])|--(?:proxy-)?user)[ =]?[\"']?"
    r"(?!(\w+):\2\b|\d+:\d)[^\s:\"'/]{1,100}:)[^\s\"'(][^\s\"']*"
    r"|\b((?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks|webhook\.office\.com/webhookb2)/)[\w/@-]+"
)
"""`curl -u user:password`, and an address that lets anybody post: what stands before the secret part stays."""
_SLASHES = r"(?:\\?/){2}"
_ADDRESS_OPENS = (
    rf"(?:(?P<same>[\"'`])|(?P<angle><)|(?P<curly>\u201c)|(?P<guillemet>\u00ab)|(?<![\w+.:\"'`<\u201c\u00ab-]))"
    rf"(?:[\w+.-]|:(?!\\?/))*+:{_SLASHES}"
)
"""The mark right before an address, if there is one, and its scheme."""
_ADDRESS_ENDS = r"(?:(?(same)(?P=same)|(?(angle)>|(?(curly)\u201d|(?(guillemet)\u00bb|(?!)))))(?:[\s,;:)\]}\\]|$))"
"""That mark's other half. Any other mark can be a part of the password."""
_NO_HOST = r"(?:v\d+\.[\d.]*\d|sha\d{3}:[0-9a-f]{32,})(?![\w:/-]|\.\w)"
"""What can stand behind an `@` and can be no host: a version and a digest."""
_PORT = r":\d{1,5}(?:\\?/|[?#])"
_WEB_HOST = rf"(?:(?<=http://)|(?<=https://)|(?<=http:\\/\\/)|(?<=https:\\/\\/))[\w-]*\.[\w.-]+{_PORT}"
_SSH_HOST = rf"(?:(?<=ssh://)|(?<=ssh:\\/\\/))(?:[^\s/:@]+@)?[^\s/:@]+{_PORT}"
_OWN_HOST = rf"(?:localhost|\d{{1,3}}(?:\.\d{{1,3}}){{3}})(?:{_PORT}|:\d{{1,5}}(?![\w@]))"
_LOGIN = re.compile(
    rf"({_ADDRESS_OPENS})(?!{_WEB_HOST}|{_SSH_HOST}|{_OWN_HOST})"
    rf"[^\s/?#:\"'`<>\ue000]{{0,200}}:(?!{_SLASHES})(?:(?!{_ADDRESS_ENDS})[^\s\ue000]){{1,2000}}@(?!{_NO_HOST})",
    re.IGNORECASE,
)
"""A user and a password before the host of an address, whatever its scheme.

The password goes up to the last `@` of the word, as nobody can tell where one that holds an `@` or a `/` ends. What its
client reads as a host and its port is no login; but a login can look like one, as in `db:5/x@y`.
"""
_USER = re.compile(rf"(\bhttps?:{_SLASHES})(?:(?:[\w~%!$&+=:-]|\.(?!\.)){{1,500}}@)+", re.IGNORECASE)
"""A user alone, which can be a token. In another scheme it stays, as in `ssh://git@host`."""
_SAID = r"(?:pass(?:word|wd)?|pwd?|secret|token)"
"""The word for a password where a manual shows no real one."""
_STANDS_IN = re.compile(
    rf"\$(?:[A-Z][A-Z0-9_]+|[a-z]+(?:_[a-z]+)+|{_SAID}|\(.*)|\$?\{{+\w+\}}+|<(?:REDACTED:\w+|[\w -]+)>"
    r"|%(?:\(\w+\))?s|\.{3}|\*+|x+"
)
"""What a text puts where a password would stand."""

_NAMED = re.compile(
    r"(?<![A-Za-z0-9_.-])(?!credential\))([A-Za-z0-9_.-]+)(?=[\\\"'`*\])]{0,4}"
    r"(\s{0,3}(?::\s?[A-Za-z_.\[\]| ]{1,40}=(?!=)|[!:]?={1,3}>?|:(?!//)|[\uff1a|>])[\s*]{0,4}|\sis\s| ))"
)
"""A word and what may set a value behind it: `=`, a type and `=`, `:`, a table's or a tag's mark, ` is ` or a space."""
_SCHEME = r"(?:(?:bearer|basic|token|digest)\s+)?"
_OPENED = re.compile(
    r"([A-Za-z_][\w.]{0,60}[(\[]\s?)?(?:[bfru]{0,2}(\\{0,3}[\"'])|[`\u201c]?)",
    re.IGNORECASE,
)
"""What may stand before the value itself: a call or an index, and a quote."""
_VALUE = re.compile(
    rf"{_SCHEME}(?:[^{_ENDS}\\&;,|()\[\]{{}}]"
    rf"|[&;,|()\[\]{{}}](?=[^{_ENDS}&;,.|()\[\]{{}}])(?![\w-]+(?:[=;]|:\s)|{_MARKER})|\\(?![\\nrtu\"']))+",
    re.IGNORECASE,
)
"""A value without quotes. A mark inside it belongs to it when neither a space, a next name nor a marker follows."""
_MORE_WORDS = frozenset(
    [
        *("AUTHORIZATION", "BEARER", "DBPASS", "JWT", "PASS", "PASSPHRASE", "PGPASSWORD", "PW", "PWD", "SIG"),
        *("SIGNATURE", "SSHPASS"),
    ]
)
_OFTEN_PLAIN = frozenset({"KEY", "KEYS", "AUTH", "PAT", "SIG", "SIGNATURE"})
"""Words that name other things too, such as a ticket's key: there only a long mix of letters and digits counts."""
_SURE_KEY = re.compile(r"(?:API|ACCESS|PRIVATE|SECRET|SIGNING|ENCRYPTION|ACCOUNT)_KEYS?(?:_|$)")
_PASSWORD = re.compile(r"PASSW|PASSP|PWD")
"""What may hold spaces, in quotes."""
_ABOUT = re.compile(
    r"_(?:FILE|PATH|DIR|UR[LI]|NAME|ID|TYPE|COUNT|LIMIT|SIZE|LENGTH|ENV|EXPIRY|TTL|ENDPOINT|HELPER)S?$"
    r"|(?:PAGE|CONTINUATION)_TOKEN$|^PASS_?$"
)
"""The end of a name that says something of a credential and does not hold one; a page's token; a test's `PASS`."""
_MIXED = re.compile(r"(?=\d*[A-Za-z])(?=[A-Za-z]*\d)[A-Za-z0-9]{12,}")
_WORD = re.compile(r"[A-Z]{0,4}[a-z]{1,20}(?:[A-Z][a-z]{2,20}){0,4}|[A-Z]{1,20}|")
_NO_SECRET = re.compile(
    rf"{_SCHEME}(?:[<{{$(\[].*|%(?:[sd(].*|\w+%))|\W+|x+|your\b.*|v?\d+(?:\.\d+)+|(?-i:[A-Z]{{1,10}}-\d{{1,6}})|https?://.*"
    r"|none|null|true|false|undefined|(?:~|\.{1,2})?/[\w.-]+/.*|[A-Za-z]:[\\/].*",
    re.IGNORECASE | re.DOTALL,
)
"""A placeholder, a version, a ticket, a constant, an address, or a path, which is cleaned as one."""


_LOOK = 2_000
"""How much of a value is read before it counts as one."""


def _without_values(text: str, paths: Iterable[re.Pattern[str]]) -> tuple[str, int]:
    """`text` without the literal value that stands beside each name of a credential, and how many there were.

    A name, a call, an attribute, a type and a placeholder are no literal. A bare word is one only where the text can
    mean nothing else: in quotes, and right behind the `=` of a setting, an option or a query. A value ends where one
    of `paths` opens: the start of a path taken with it would leave the rest of the path.
    """
    kept, at, times = [], 0, 0
    opening = _openings(text, paths)
    for found in _NAMED.finditer(text):
        name, sep = found[1], found[2]
        if text[max(0, found.start() - 1) : found.start()] == "\\":
            bare = re.sub(r"^(?:[nrt]|u[0-9A-Fa-f]{4})", "", name)  # what is left of a written `\n`
            name = bare if _secret(_words(bare)) else name
        option, words = "--" in name, _words(name)
        if found.start() < at or not _secret(words) or _ABOUT.search(words):
            continue
        if sep == " " and not option and not _PASSWORD.search(words):  # as in a `.netrc`
            continue
        setting = sep == "=" and (option or name.isupper())
        start, end, how = _span(text, found.end(2), setting, opening, _LOOK)
        shown, close = text[start:end], text[end : end + 2]
        before = text[max(0, found.start() - 3) : found.start()].rstrip()
        if sep == "=" and not how and not before.endswith(("(", ",")) and close[:1] not in (",", ")"):
            how = "setting"  # and no argument of a call
        if len(shown) >= 4 and (sep.strip() != ">" or close == "</") and _is_value(words, sep.strip(), shown, how):
            if not how.startswith(("quote", "call")) and end - start > _LOOK // 2:  # a longer one goes to its end
                end = _span(text, found.end(2), setting, opening, len(text))[1]
            kept += [text[at:start], CREDENTIAL]
            at, times = end, times + 1
    return "".join([*kept, text[at:]]), times


def _openings(text: str, paths: Iterable[re.Pattern[str]]) -> Callable[[int], int]:
    """Where the next of `paths` opens from a place on, asked in rising order: each part of `text` is read once."""
    held = {path: -1 for path in paths}

    def following(start: int) -> int:
        for path, at in held.items():
            if at < start:
                found = path.search(text, start)
                held[path] = found.start() if found else len(text)
        return min(held.values(), default=len(text))

    return following


def _span(text: str, at: int, setting: bool, opening: Callable[[int], int], look: int) -> tuple[int, int, str]:
    """Where the value at `at` begins and ends, and what holds it: `quote`, `call`, `setting` or nothing.

    It reads no more than `look` characters of one without quotes: names can follow each other in one long word, and
    each would read it all.
    """
    opened = _OPENED.match(text, at)
    assert opened  # each part of it may be missing
    start, call, quote = opened.end(), opened[1], opened[2]
    end = text.find(quote, start, start + 500) if quote else -1
    if end >= 0:
        return start, end, "call" if call else "quote"
    if call and not setting:
        return start, start, "call"
    start = opened.start(1) if call else start  # a password may hold `(`
    if (value := _VALUE.match(text, start, start + look)) is None:
        return start, start, ""
    end = min(value.end(), opening(start))
    return start, start + len(text[start:end].rstrip("()[]{}.,;:!?*|&")), "setting" if setting else ""


def _is_value(words: str, sep: str, shown: str, how: str) -> bool:
    """Whether `shown`, the value of the name `words`, is a credential itself and no name of one."""
    if "\n" in shown or _NO_SECRET.fullmatch(shown) or re.search(rf"\({_MARKER}", shown):
        return False
    if not _SURE_KEY.search(words) and not any(map(_secret, {*words.split("_")} - _OFTEN_PLAIN)):
        return bool(_MIXED.search(shown))
    if re.match(rf"(?=\S+\s){_SCHEME}(?<=\s)", shown, re.IGNORECASE):
        return how == "quote" or "AUTHORIZATION" in words
    parts = re.split(r"[._/:|-]", shown)
    word = all(_WORD.fullmatch(part) or (not part.isascii() and part.isalpha()) for part in parts)
    if word and re.fullmatch(r"[\w.]+", shown) and _secret(_words(shown)):
        return False  # `password=db_password`
    if how == "quote":
        return " " not in shown or bool(_PASSWORD.search(words))
    if sep in ("", "is", "|"):  # prose more often than not
        return bool(re.search(r"\d", shown) and re.search(r"[A-Za-z]", shown))
    return how == "setting" or not word


def _secret(words: str) -> bool:
    return secrets.looks_like_secret_name(words, _MORE_WORDS)


def _words(name: str) -> str:
    """`name` in capitals, with `_` between its words."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|[^A-Za-z0-9]+", "_", name).upper()


# --- Web addresses and paths ------------------------------------------------------------------------------------------

_S = r"(?:\\?/|%2[Ff]|\\u002[Ff])+"
"""A path's separator, also doubled, or as JSON or an address may escape it."""
_AT = rf"(?:(?<![A-Za-z0-9./~\\])|(?<=(?<![\w-])-[A-Za-z])|{_NEW}|(?<=\.\.\.|\w\w\.))"
"""Where a path may start: not inside another path or word, though after an option like `-I`."""
_WEB = re.compile("https?://", re.IGNORECASE)
_ADDRESS = "\ue000"
"""Stands for each web address while the rest is cleaned, and no path runs over it."""
_URL = re.compile(
    rf"{_ADDRESS}|https?://(?:[\w/?=&%]|\.(?!\.)|[#!$+@~-](?!{_S}(?:home|Users|root|tmp|mnt|media|private|Volumes){_S})"
    r"|:(?=\d{1,5}(?![\w-])|//\w))+",
    re.ASCII | re.IGNORECASE,
)
"""A web address, which stays whole. Any mark that prose puts behind one ends it, also where an address may have it."""

_STOP = rf"{_ENDS}|,;"
_STEP = rf"[^{_STOP}\\()\]]|\((?!{_MARKER})|[)\]](?=[/\\])|'(?=\w)"
_BRANCH = r"[A-Z][A-Za-z0-9_]*-\d+/|\d+/\d"
"""What stands beside a path as often as in it: a branch that starts with its ticket, and a fraction."""
_CAPITAL = rf"(?!{_BRANCH})[A-Z0-9(][^{_STOP}:/\\]*"
_ON = (
    rf"(?:(?<![.:!?])|(?<= [A-Z]\.)) (?:(?:{_CAPITAL}|[-&+\u2013]) ){{0,3}}{_CAPITAL}(?=[/\\])"
    r"|(?<![.:!?])(?<!\.\w\w)(?<!\.\w{3})(?<!\.\w{4}) "
    rf"(?:{_CAPITAL} ){{0,3}}[A-Z][\w()&+-]*\.[A-Za-z]\w{{1,4}}(?![\w/\\])"
    rf"|(?<![.:!?]) [^{_STOP}:/\\]+(?=/[^{_STOP}]*\.[A-Za-z]\w{{1,4}}(?!\w))"
    rf"|,(?=[\w.-]+[/\\])"
)
"""A space inside a path: behind words with a capital comes a separator, or a file where the path had none yet, or
behind any one word comes the way to a file. And a comma, when a separator follows without a space."""
_REST = re.compile(rf"(?:\\+(?:[ /]|(?![nrtu])\w)|{_STEP}|{_ON})*")
_REST_BACK = re.compile(
    rf"(?:\\+(?![nrt](?!\w))|{_STEP}|{_ON}|(?<![.:!?])(?: [^{_STOP}:/\\]+){{1,5}}(?=\\(?![nrt](?!\w))))*"
)
"""The same below a drive or a share, where the separator itself tells a path from prose."""
_CLOSED = {
    mark: re.compile(
        rf"(?:(?! --?[A-Za-z])(?:[^{end}\n{_ADDRESS}]|{end}(?=\w))){{0,1000}}(?={end}|{_ADDRESS}| --?[A-Za-z])"
    )
    for mark, end in {'"': '"', "'": "'", "`": "`", "\u201c": "\u201d", "\u00ab": "\u00bb"}.items()
}
"""For a path right behind an opening mark: all up to the closing one, or to the next option of a command."""

_LEAD = rf"(?:\b{_NOT_NEW}|{_NEW})[a-z][a-z0-9+-]{{0,20}}://(?:[^{_ENDS}]{{0,120}}?[^{_ENDS}/\\])?"
"""A scheme and what may stand before a path in such a link. It ends at no separator, so a long run is read once."""
_LINK = re.compile(rf"(?:\b|{_NEW})file://|(?={_LEAD}{_S}(?:home|Users|root){_S})[a-z][a-z0-9+-]*://", re.IGNORECASE)
_LOCAL = re.compile(
    r"(?=[/\\%.~$-]|[A-Za-z]--)(?:"
    + "|".join(
        (
            rf"{_AT}(?:{_S}(?:var|usr|export|nfs|data|srv|host|System{_S}Volumes{_S}Data)|{_S}[A-Za-z](?={_S}Users))?"
            rf"{_S}(?:home|Users){_S}(?=[^\s'\"`<>|),;])",
            rf"{_AT}\.\.(?:{_S}\.\.){{2,}}{_S}(?:home|Users){_S}",
            rf"{_AT}{_S}(?:net|nas){_S}(?:home|[Uu]sers){_S}",
            rf"{_AT}{_S}(?:root|tmp)(?![\w-]|\.\w)",
            rf"{_AT}(?:{_S}run)?{_S}(?:mnt|media|cygdrive|Volumes){_S}",
            rf"{_AT}{_S}(?:private|var{_S}folders|run{_S}user){_S}",
            rf"(?:(?<![A-Za-z0-9~/.\\])|(?<=\.\.\.)|{_NEW})~(?:[A-Za-z_][\w-]*+(?!~)|{_S})",
            rf"\$(?:HOME|\{{HOME\}}){_S}",
            rf"(?:(?<![A-Za-z0-9-])|{_NEW})(?:[A-Za-z]-)?-(?:home|Users)-(?=\w)",
        )
    )
    + ")"
)
"""How a path opens that says something of its machine, whoever it belongs to; the last is a folder of transcripts."""
_LOCAL_BACK = re.compile(
    r"(?=[\\%$]|[A-Za-z]:)(?:"
    + "|".join(
        (
            rf"(?:(?<![A-Za-z0-9])|{_NEW})[A-Za-z]:(?:/|\\(?![nrt](?!\w)))[\\/]*",
            rf"(?:(?<![\\A-Za-z0-9.$-])|{_NEW})(?:\\+[\w.$-]+){{0,20}}\\+(?:home|Users)\\+",
            rf"(?:(?<![\\A-Za-z0-9])|{_NEW})(?:\\\\[\w.?-]+\\|\\{{4}}[\w.?-]+\\\\)(?=[\w$])",
            r"(?:%(?:USERPROFILE|HOMEPATH|(?:LOCAL)?APPDATA)%|\$env:(?:USERPROFILE|HOMEPATH|(?:LOCAL)?APPDATA))[\\/]+",
        )
    )
    + ")"
)

_MAIL = re.compile(
    rf"(?:{_NEW}|(?<![\w.+%-]){_NOT_NEW})"
    r"(?!git@)[\w.+%-]+(?:'[\w.+%-]+){0,3}@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}"
)
_MAIL_IN_URL = re.compile(r"(?<![\w.+-])[\w.+-]+(?:@|%40)(?!v?\d+\.\d)[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
_UUID = re.compile(
    rf"(?:(?<![0-9A-Fa-f])|{_NEW})[0-9A-Fa-f]{{8}}(?:-[0-9A-Fa-f]{{4}}){{3}}-[0-9A-Fa-f]{{12}}(?![0-9A-Fa-f])"
)

_ORDINARY = (
    "account agent alternate another anthropic archive backup batch builder claude client cloud codex company default "
    "desktop docker extra fable first fourth general group haiku heavy house laptop large local main mobile "
    "office opus other personal plain primary private product production public queue remote research review "
    "reviewer runner sandbox second secondary server shared shipyard small sonnet spare staff staging standard studio "
    "third tools worker workers"
)
_PLAIN_WORDS = frozenset(_ORDINARY.split())
"""Account names that ordinary text uses too. No list is complete: a name outside it is cut wherever it stands."""


# --- Cleaning ---------------------------------------------------------------------------------------------------------


def clean(text: str, places: Places) -> tuple[str, int]:
    """`text` without what belongs to one machine or person, and how many places changed. It never refuses.

    A path in a checkout becomes relative, one in a scratch folder keeps its file's name, and any other path of a
    known kind, an e-mail address, a session id, a UUID, an account name and what looks like a credential become a
    marker. Web addresses, `/sy:…` commands and other paths such as `/api/v2` stay. Scrub credentials before this,
    never after it alone.
    """
    changed = 0

    def swap(pattern: re.Pattern[str], make: str | Callable[[re.Match[str]], str], part: str) -> str:
        nonlocal changed
        part, times = pattern.subn(make if callable(make) else lambda match: make, part)
        changed += times
        return part

    def cut(opening: re.Pattern[str], rest: re.Pattern[str], part: str, kinds: list[str] | None = None) -> str:
        nonlocal changed
        part, times = _cut(opening, rest, part, kinds)
        changed += times
        return part

    text = swap(_TOKEN, CREDENTIAL, swap(_KEY_BLOCK, CREDENTIAL, text))
    for login in (_LOGIN, _USER):
        text = swap(login, lambda match: match[1], text)
    known = _known_places(places)
    text, times = _without_values(text, [_WEB, _LOCAL_BACK, _LOCAL, *([known[0]] if known else [])])
    changed += times
    text = swap(_PART, lambda match: (match[1] or match[3]) + CREDENTIAL, text)
    addresses: list[str] = []

    def held(match: re.Match[str]) -> str:
        addresses.append(swap(_MAIL_IN_URL, _EMAIL, match[0]))
        return _ADDRESS

    text = _URL.sub(held, text)
    names = _account_names(places.accounts)
    ids = _literal(places.ids)
    if known:
        text = cut(known[0], _REST, text, known[1])
    for opening, rest in ((_LINK, _REST), (_LOCAL_BACK, _REST_BACK), (_LOCAL, _REST)):
        text = cut(opening, rest, text)
    text = swap(ids, _SESSION, text) if ids else text
    text = swap(_MAIL, _EMAIL, swap(_UUID, _ID, text))
    text = swap(names, _ACCOUNT, text) if names else text
    back = iter(addresses)
    return re.sub(_ADDRESS, lambda match: next(back), text), changed


_LIKE_TOKEN = re.compile(r"\s*(?=\S*[A-Za-z])(?=\S*\d)[^\s,]{16,}")
_SMALL = r"(?:[A-Z]?[a-z]+\d{0,3}|[A-Z]+|\d{1,3})"
_LIKE_WORDS = re.compile(rf"{_SMALL}(?:[/._-]+{_SMALL})+")
"""A path or a test's name, and no token: each of its parts is one plain word, with a short number at most."""
_BARE = re.compile(r"(?=\D*\d)[A-Za-z0-9]{20,}:?@")
"""A token that stands as the user of an address."""
_OF_A_COOKIE = re.compile(
    r"\s*(?:samesite|path|domain|expires|max-age|httponly|secure|partitioned)\s*(?:=.*)?", re.IGNORECASE | re.DOTALL
)
"""What a cookie says of itself and no value of it."""


def without_known_credentials(text: str) -> str:
    """`text` with a marker for each credential that its own form gives away, whatever stands beside it.

    So a vendor's token, a key, a login, an address that lets anybody post, and what a request sends. What has such a
    form and can be meant otherwise stays: `without_named_values` takes that.
    """

    def token(match: re.Match[str]) -> str:
        return CREDENTIAL if match["sent"] is None or _sent(match["sent"]) == "known" else match[0]

    text = _TOKEN.sub(token, _KEY_BLOCK.sub(CREDENTIAL, text))
    text = _LOGIN.sub(lambda match: CREDENTIAL if _login(match) == "known" else match[0], text)
    # A user alone, as in `ssh://git@host`, gives nobody access unless it is a token itself.
    text = _USER.sub(lambda match: CREDENTIAL if _BARE.fullmatch(match[0], match.end(1)) else match[0], text)
    return _PART.sub(lambda match: _part(match, "known"), text)


def without_named_values(text: str) -> str:
    """`text` with a marker for each value that stands beside a credential's name, which can mean something else."""
    text = _TOKEN.sub(lambda at: CREDENTIAL if at["sent"] and _sent(at["sent"]) == "maybe" else at[0], text)
    text = _LOGIN.sub(lambda match: CREDENTIAL if _login(match) == "maybe" else match[0], text)
    text = _PART.sub(lambda match: _part(match, "maybe"), text)
    return _without_values(text, [_WEB, _LOCAL_BACK, _LOCAL])[0]


def _sent(text: str) -> str:
    """Whether what a request sends is a credential, by its form: `known`, `maybe`, or nothing."""
    if (scheme := re.match(r"(?:bearer|basic)\s", text, re.IGNORECASE)) is not None:
        return "maybe" if _LIKE_WORDS.fullmatch(text[scheme.end() :].strip("./~=-")) else "known"
    values = [part for part in re.split("[;,]", text.partition(":")[2]) if not _OF_A_COOKIE.fullmatch(part)]
    if any(_LIKE_TOKEN.match(value.partition("=")[2]) for value in values):
        return "known"
    return "maybe" if any("=" in value for value in values) else ""


def _login(match: re.Match[str]) -> str:
    """As `_sent`, of a match of `_LOGIN`."""
    password = match[0].removeprefix(match[1]).partition(":")[2].removesuffix("@")
    if _STANDS_IN.fullmatch(password):
        return ""
    if re.fullmatch(_SAID, password, re.IGNORECASE):  # `https://user:password@host`, as a manual has it
        return "maybe"
    if not re.match(_PORT, f":{password}"):
        return "known"
    # A host and its port more often than a password, as in `postgres://db:5432/app?x=a@b`; but it can hold an address.
    inner = _LOGIN.search(f"{password}@")
    return (inner and _login(inner)) or "maybe"


def _part(match: re.Match[str], which: str) -> str:
    """`match` of `_PART` with a marker for its secret part, where that is one of `which`."""
    before = match[1] or match[3]
    value = match[0][len(before) :]
    shown = value.rstrip("`.,;:!?)]")
    if _STANDS_IN.fullmatch(shown) or re.search(r"u[ =]?[\"']?\+", before):  # `date -u +%H:%M`
        return match[0]
    # `docker run -u app:staff` names a group, and a number can be one too. Behind `curl` it is a password,
    # which a manual may only name, as in `curl -u user:password`.
    small = match[1] and re.fullmatch(r"[a-z_-]+|\d{1,5}", shown)
    line = match.string.rfind("\n", 0, match.start()) + 1
    curl = small and match.string.find("curl", line, match.start()) >= 0
    found = "maybe" if small and (not curl or re.fullmatch(_SAID, shown)) else "known"
    return f"{before}{CREDENTIAL}{value[len(shown) :]}" if found == which else match[0]


def _cut(opening: re.Pattern[str], rest: re.Pattern[str], text: str, kinds: list[str] | None) -> tuple[str, int]:
    """`text` with a marker for each path that opens like `opening`; `kinds` says what kind each of its groups is."""
    made, at, times = [], 0, 0
    while found := opening.search(text, at):
        kind = kinds[found.lastindex - 1] if kinds and found.lastindex else "private"
        # Below a checkout the rest stays in the text, where a second path may follow in it.
        end = found.end() if kind == "repo" else _end(text, found, rest)
        path = text[found.start() : end]
        mark = path[len(path.rstrip(".:!?")) :]
        if kind == "repo":
            below = path[-1:] == "/" and re.match(_STEP, text[end : end + 2])
            shown = "" if below else "(the repository)"
        elif kind == "scratch":
            name = text[found.end() : end - len(mark)].rstrip("\\/").rpartition("/")[2]
            tick = "" if _in_span(text, found.start()) else "`"
            shown = f"{tick}{name or 'scratch folder'}{tick} {_FAR}{mark}"
        else:
            shown = LOCAL_PATH + mark
        made += [text[at : found.start()], shown]
        at, times = max(end, found.end()), times + 1
    return "".join([*made, text[at:]]), times


def _end(text: str, found: re.Match[str], rest: re.Pattern[str]) -> int:
    """Where the path ends whose opening is `found`."""
    before, closed = text[found.start() - 1 : found.start()] if found.start() else "", None
    if before in _CLOSED and before and (before != "`" or _in_span(text, found.start())):
        closed = _CLOSED[before].match(text, found.end())
    tail = rest.match(text, found.end())
    return max(match.end() for match in (found, closed, tail) if match)


def _in_span(text: str, at: int) -> bool:
    """Whether a code span is open at `at`, by the marks before it on its line."""
    return text.count("`", text.rfind("\n", 0, at) + 1, at) % 2 == 1


@functools.lru_cache(maxsize=8)
def _known_places(places: Places) -> tuple[re.Pattern[str], list[str]] | None:
    """One pattern for every known folder, in each way it is written, and the kind of each in the pattern's order."""
    kinds: dict[str, str] = {}
    home = str(Path.home())
    for kind in ("private", "scratch", "repo"):  # a folder of two kinds is the last one
        for folder in getattr(places, kind):
            kinds[folder] = kind
            if home != "/" and folder.startswith(f"{home}/"):
                for short in ("~", "$HOME", "${HOME}"):
                    kinds[f"{short}{folder.removeprefix(home)}"] = kind
    if not kinds:
        return None
    # The longest first: a worktree inside the scratch folder is a checkout.
    ordered = sorted(kinds, key=len, reverse=True)
    names = [_S.join(re.escape(step) for step in folder.split("/")) for folder in ordered]
    # A name that only starts like the folder's is another folder, and so is a path that climbs out of it.
    options = [rf"({name})(?![\w-]|\.\w|{_S}\.\.)(?:{_S})?" for name in names]
    opening = rf"(?=[/\\%~$]|[a-z][a-z0-9+-]{{0,20}}:)(?:{_LEAD}|{_AT})"
    return re.compile(rf"{opening}(?:{'|'.join(options)})", re.IGNORECASE), [kinds[folder] for folder in ordered]


@functools.lru_cache(maxsize=8)
def _account_names(names: tuple[str, ...]) -> re.Pattern[str] | None:
    """Every account name as a whole word; a short or ordinary one only where the text says that it is an account."""
    options = []
    for name in sorted(filter(None, map(str.strip, names)), key=len, reverse=True):
        letters = sum(char.isalpha() for char in name)
        if letters < 5 or name.casefold() in _PLAIN_WORDS:
            word = rf"(?<![\w-]){re.escape(name)}(?![\w-])"
            options += [
                rf"(?<=\baccount ){word}",
                rf"(?<=\baccount: ){word}",
                rf"(?<=\baccount[=:]){word}",
                rf"(?<=\baccount [\"'`]){word}",
                rf"{word}(?=[\"'`]? accounts?\b)",
            ]
        else:
            options.append(rf"(?:(?<![A-Za-z0-9])|{_NEW}){re.escape(name)}(?![A-Za-z0-9])")
    return re.compile("|".join(options), re.IGNORECASE) if options else None


@functools.lru_cache(maxsize=8)
def _literal(values: tuple[str, ...]) -> re.Pattern[str] | None:
    return re.compile("|".join(map(re.escape, sorted(values, key=len, reverse=True)))) if values else None


_COLOURS = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_BREAKS = re.compile("\r\n?|[\x0b\x0c\x85\u2028\u2029]")
_CONTROLS = re.compile("[\x00-\x08\x0e-\x1f\x7f-\x9f\ud800-\udfff]")


def shareable(text: str, *, scrub: Scrub, places: Places) -> tuple[str, int]:
    """`text` as it may leave the machine, such as the copy of a plan's draft, and how many places `clean` changed.

    It scrubs, then cleans, then scrubs once more. Lines and layout stay.
    """
    plain = _CONTROLS.sub("\ufffd", _BREAKS.sub("\n", _COLOURS.sub("", scrub(text))))
    cleaned, changed = clean(plain, places)
    # `post-comment` takes the literal id for a machine log and refuses the comment.
    return scrub(cleaned).replace(METRICS_ID, "the ship metrics log"), changed
