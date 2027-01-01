"""The cleaning over composed texts: each private value, and each useful one, beside each mark and web address."""

from __future__ import annotations

import itertools
import re
import subprocess
import time

import pytest

from sy_tools import config
from sy_tools.cleaning import Places, clean, without_known_credentials, without_named_values

UUID = "0f8fad5b-d9cb-469f-a165-70867728950e"
PLACES = Places(
    repo=("/srv/w/repo",),
    scratch=("/srv/scratch/T-1",),
    private=("/srv/w",),
    ids=("session_01AbCdEf",),
    accounts=("ana-work", "claude"),
)
MIXED = "A1b2C3d4"
"""A part of the made-up tokens. They are put together here, so that no scanner takes one for a real token."""
PRIVATE = {
    "/home/bob/zed/x": ("bob", "zed"),
    "/Users/bob/Documents/Zed Merger/plan.md": ("bob", "Zed", "Merger"),
    "/Users/bob/Zed Merger.pdf": ("bob", "Zed", "Merger"),
    "/Users/Bob J. Zed/x": ("Bob", "Zed"),
    "/Users/bob/OneDrive - Zed/plan.md": ("bob", "Zed"),
    "/home/bob/zed merger/plan.md": ("bob", "zed", "merger"),
    "/home/bob/zed,merger/x": ("bob", "zed", "merger"),
    "/home/bjørn/zed": ("bjørn", "zed"),
    "~/zed/x": ("zed",),
    "~bob": ("bob",),
    "${HOME}/zed": ("zed",),
    "/srv/w/zed/x": ("/srv", "zed"),
    "/media/bob/zed": ("bob", "zed"),
    "/cygdrive/c/Users/bob/x": ("bob", "Users"),
    "/run/user/1000/zed": ("1000", "zed"),
    "C:\\Users\\bob\\Zed Merger\\x": ("bob", "Zed", "Merger"),
    "C:\\\\Users\\\\bob\\\\zed": ("bob", "zed"),
    "D:/work/zed": ("work", "zed"),
    "\\\\server\\share\\bob": ("bob", "share"),
    "\\\\?\\C:\\Users\\bob": ("bob", "Users"),
    "%USERPROFILE%\\zed": ("zed",),
    "-Users-bob-code-zed/a.jsonl": ("bob", "zed"),
    "C--Users-bob-zed": ("bob", "zed"),
    "%2Fhome%2Fbob%2Fzed": ("bob", "zed"),
    "file:///home/bob/zed": ("bob", "zed"),
    "ana@example.com": ("ana", "example.com"),
    "session_01AbCdEf": ("session_01",),
    UUID: ("0f8f",),
    "agent-ana-work.log": ("ana-work",),
    "PASSWORD=hunter22pw": ("hunter",),
    'dbPassword: "hunter22pw"': ("hunter",),
    "--token=swordfish": ("swordfish",),
    "ghp_" + MIXED * 5: ("A1b2",),
    "sk_live_" + MIXED * 3: ("A1b2",),
    "https://bob:hunter22pw@git.example.net/r": ("bob", "hunter"),
}
"""Each private value, and what of it must not be left."""
USEFUL = [
    *("/sy:ship T-1", "/api/v2/items", "claude/t-1-x", "TASK-123/fix", "src/home/page.tsx", "1.64.0", "v2.1.0-rc.1"),
    *("`key = f(x)`", "token=$TOKEN", "password: str", "owner/repo", "HEAD~1", "s3://bucket/tmp/x"),
    "https://docs.example.org/home/page?p=/tmp/x#L10",
]
MARKS = [
    *("", "\\n", "\\t", "\n", " ", ",", ", ", ";", ")", "](", "(", "[", "]", "{", "}", ":", ": ", "|", "<", ">", "="),
    *("!", "?", '"', "'", '\\"', "`", "**", "*", "_", " - ", " | ", " > ", "...", ". ", "\\r\\n", "\\u0022", "&quot;"),
    *("\u2026", "\u2014", "\u2013", "\u2192", "\u2022 ", "\u201c", "\u201d", "\u2018", "\u201e", "\u00ab", "\u00bb"),
    *("\u3001", "\u3002", "\uff0c", "\uff1a", "\uff08", "\uff09", "\u300c", "\u300d", "\u00a0", "\u200b", "\u202f"),
]
ADDRESSES = [
    "https://ci.example.org/1",
    "https://ci.example.org",
    "`https://ci.example.org/a/-/b`",
    "http://localhost:8000",
]
BESIDE = dict.fromkeys(
    [
        *((address, mark, "", "") for address in ("", *ADDRESSES) for mark in MARKS),
        *(("", mark, after, "") for mark in ("", '"', "`") for after in MARKS),
        *(("", "", after, ADDRESSES[0]) for after in MARKS),
    ]
)
"""An address and a mark before the value, and a mark and an address behind it."""


def fault(value: str, address: str, before: str, after: str, behind: str) -> tuple[object, ...] | None:
    """What is wrong with the cleaning of `value` between these, or None."""
    if joined(address, before, value) or (behind and after in ("", "_")):
        return None  # a letter behind `_` or nothing is a part of the path's last name
    made, count = clean(f"on {USEFUL[2]} {address}{before}{value}{after}{behind} then {USEFUL[1]}", PLACES)
    left = [part for part in PRIVATE[value] if part in made]
    lost = [kept for kept in (USEFUL[1], USEFUL[2], address.strip("`"), behind) if kept not in made]
    more = clean(made, PLACES) != (made, 0)
    return (made, left, lost, more) if left or lost or more or not count else None


def joined(before: str, mark: str, value: str) -> bool:
    """Whether `value` is a part of a longer word or address here, and so is not what it is when it stands alone."""
    if before and mark in ("", "!", "?", "=", "_"):
        return True
    # `https://host:ana@example.com` is how a login is written, and is cut as one.
    return before.endswith((".org", "8000")) and mark == ":" and "@" in value


@pytest.mark.parametrize("value", PRIVATE)
def test_no_private_value_is_left_whatever_stands_beside_it(value):
    failed = [(beside, found) for beside in BESIDE if (found := fault(value, *beside))]
    assert not failed, f"{len(failed)} of them, such as {failed[:4]}"


@pytest.mark.parametrize("value", USEFUL)
def test_useful_text_stays_whatever_stands_beside_it(value):
    texts = [f"see {address}{before}{value}{after}{behind} then" for address, before, after, behind in BESIDE]
    changed = [(text, made[0]) for text in texts if (made := clean(text, PLACES)) != (text, 0)]
    assert not changed, f"{len(changed)} of them, such as {changed[:4]}"


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("https://bob:hunter22pw@git.example.com/r.git", "https://git.example.com/r.git"),
        ("https://bob:p@ss@git.example.com/r.git", "https://git.example.com/r.git"),
        ("https://bob:pa/ss@git.example.com/r.git", "https://git.example.com/r.git"),
        ("https://sometoken@git.example.com/r", "https://git.example.com/r"),
        ("https://x-token:abc123def@git.example.com/r", "https://git.example.com/r"),
        ("https://a.example.com/?to=https://bob:pw@b.example.com", "https://a.example.com/?to=https://b.example.com"),
        ("https:\\/\\/bob:hunter22pw@git.example.com\\/r", "https:\\/\\/git.example.com\\/r"),
        ("postgres://bob:hunter22pw@db:5432/x", "postgres://db:5432/x"),
        ("https://x.example.com/a?access_token=abc123def&b=1", "https://x.example.com/a?access_token=(credential)&b=1"),
        ("https://x.example.com/a?to=ana%40example.com", "https://x.example.com/a?to=(e-mail address)"),
        ("curl -u bob:hunter22pw https://x.example.com", "curl -u bob:(credential) https://x.example.com"),
        ("https://hooks.slack.com/services/T0/B0/abc", "https://hooks.slack.com/services/(credential)"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----\nthen", "(credential)\nthen"),
        ("-----BEGIN PRIVATE KEY-----\nMIIE", "(credential)"),
        ("Cookie: id=abc; theme=dark", "(credential)"),
        ('sent `Cookie: id="Zk3x9QabZk3x9QabZk3x"` along', 'sent `(credential)"` along'),
    ],
)
def test_a_login_and_a_known_shape_go_and_the_host_stays(text, cleaned):
    assert clean(text, PLACES) == (cleaned, 1)
    assert clean(cleaned, PLACES) == (cleaned, 0)


MADE = "A1b2C3d4" * 32
B64 = MADE.replace("C3", "_-")
VENDORS = {
    **dict.fromkeys(("ghp_", "gho_", "ghu_", "ghs_", "ghr_"), MADE[:36]),
    "ghs_123456_": f"eyJ{MADE[:40]}.eyJ{MADE[:80]}.{B64[:80]}",
    "github_pat_": f"{MADE[:22]}_{MADE[:59]}",
    "glpat-": B64[:20],
    "hf_": "aBcDeFgH" * 4 + "aB",
    "npm_": MADE[:36],
    "whsec_": B64[:32].replace("_-", "+/"),
    **{f"shp{one}_": "0a1b2c3d" * 4 for one in ("at", "ca", "pa", "ss")},
    "dop_v1_": "0a1b2c3d" * 8,
    "lin_api_": MADE[:40],
    **{f"{one}k_{mode}_": MADE[:24] for one in "sr" for mode in ("live", "test")},
    "dckr_pat_": B64[:27],
}
"""What the vendors' tokens are made of, by their own descriptions: each prefix, and a value of its length and signs."""


@pytest.mark.parametrize("prefix", VENDORS)
def test_a_token_of_each_vendor_goes_whole(prefix):
    made, _ = clean(f"with `{prefix}{VENDORS[prefix]}` it ran", PLACES)
    # One that holds dots goes part by part.
    assert re.fullmatch(r"with `\(credential\)(\.\(credential\))*` it ran", made), made


@pytest.mark.parametrize(
    "text",
    [
        *("test_npm_install_uses_the_lockfile", "test_pat_is_refused_when_it_has_expired", "hf_hub_download_retries"),
        *("test_ghp_token_is_refused_in_a_record", "test_whsec_value_is_read_from_the_header"),
        *("npm_config_legacy_peer_deps=true", "sk_test_mode_is_off_in_production", "test_npm_runs_on_node_18_17.py"),
    ],
)
def test_a_tests_name_that_opens_like_a_token_stays(text):
    assert clean(text, PLACES) == (text, 0)


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        *((f"{before}hunter22pw", f"{before}(credential)") for before in ("password: ", "Password = ", "DB_PASS=")),
        *((f"{before}hunter22pw", f"{before}(credential)") for before in ("**Password:** ", "--password ", "a\\nPWD=")),
        ("the password is hunter22pw.", "the password is (credential)."),
        ("| password | hunter22pw |", "| password | (credential) |"),
        ("<password>hunter22pw</password>", "<password>(credential)</password>"),
        ("PGPASSWORD=swordfish psql", "PGPASSWORD=(credential) psql"),
        ("PASSWORD=ab1,cd(2 x", "PASSWORD=(credential) x"),
        ("https://x.example.com:8000 --token=swordfish", "https://x.example.com:8000 --token=(credential)"),
        ('{"apiKey": "zz99zz99zz99"}', '{"apiKey": "(credential)"}'),
        ('{\\"password\\": \\"swordfish\\"}', '{\\"password\\": \\"(credential)\\"}'),
        ('password: str = "correct horse battery"', 'password: str = "(credential)"'),
        ('os.environ["DB_PASSWORD"] = "swordfish"', 'os.environ["DB_PASSWORD"] = "(credential)"'),
        ('login(password=SecretStr("hunter22pw"))', 'login(password=SecretStr("(credential)"))'),
        ("Authorization: Basic Ym9iOnB3Zm9v", "Authorization: (credential)"),
        ('{"Authorization": "Bearer swordfish"}', '{"Authorization": "(credential)"}'),
        ("machine x login y password hunter22pw", "machine x login y password (credential)"),
        ("password: Sommer-2024", "password: (credential)"),
        ("X-Amz-Signature=deadbeef1234dead", "X-Amz-Signature=(credential)"),
        ("cache_key=9f8e7d6c5b4a3f2e", "cache_key=(credential)"),
        ("token=abc123def;/Users/bob/Zed Merger/x", "token=(credential);(local path)"),
    ],
)
def test_the_literal_value_beside_a_credentials_name_goes(text, cleaned):
    made, count = clean(text, PLACES)
    assert made == cleaned
    assert count == cleaned.count("(credential)") + cleaned.count("(local path)")
    assert clean(cleaned, PLACES) == (cleaned, 0)


@pytest.mark.parametrize(
    "text",
    [
        *("key = f(x)", "token = get_token()", "token = os.environ['CI_TOKEN']", "TOKEN = getenv(name)"),
        *("connect(user=user, password=password)", "password=value, retries=3", "password=db_password"),
        *("self.token = token", "auth = config.auth", "token = parser.next", "if token == other:"),
        *("password: str", "token: Optional[str] = None", "secret: SecretStr", "password: FormControl"),
        *("GH_TOKEN=$GH_TOKEN", "TOKEN=${CI_TOKEN}", "token: <token>", "password={password}", 'f"Bearer {token}"'),
        *(
            "PASSWORD=your-password-here",
            "TOKEN=<REDACTED:TOKEN>",
            'x["token"] = "$TOKEN"',
            "PASSWORD=***",
            "TOKEN=%TOKEN%",
        ),
        *("token: expired, and the secret: nobody knows", "the token is v1.64.0", "persist-credentials: false"),
        *("sort_key=created_at, ticket key: PROJ-1234", "max_tokens=200000", "token_limit: 200000", "auth: OAuth2"),
        *("AWS_ACCESS_KEY_ID: see below", "TOKEN_FILE=/etc/tokens/x", "token_url: https://x.example.com/token"),
        *("test_pass: the first one", "PASS: test_x1", "tokenizer: fast2go4it", "pypi-dependencies"),
    ],
)
def test_code_a_placeholder_and_prose_beside_such_a_name_stay(text):
    assert clean(text, PLACES) == (text, 0)


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("`/home/bob/my files/a b.txt` is", "`(local path)` is"),
        ("`https://x.example.com/a` in `/home/bob/my old files/a b`", "`https://x.example.com/a` in `(local path)`"),
        ("`https://x.example.com/a` in `/srv/scratch/T-1/r2.md`", None),
        ("'/home/bob/zed's big deal'", "'(local path)'"),
        ("`/home/bob/bin/tool --branch t-1-x`", "`(local path) --branch t-1-x`"),
        ("git worktree add /home/bob/wt claude/t-1-x", "git worktree add (local path) claude/t-1-x"),
        ("add /home/bob/wt TASK-1/fix", "add (local path) TASK-1/fix"),
        ("cp /home/bob/x.py README.md", "cp (local path) README.md"),
        ("see /home/bob/x and src/app.py", "see (local path) and src/app.py"),
        ("/home/bob/x.\\n/sy:ship T-1", "(local path).\\n/sy:ship T-1"),
        ("the log./home/bob/x", "the log.(local path)"),
        ("~/a\\tfile:///home/bob/x\\nana@example.com", "(local path)\\t(local path)\\n(e-mail address)"),
        ("ana@example.com...file:///home/bob/x", "(e-mail address)...(local path)"),
    ],
)
def test_a_path_goes_to_its_end_and_what_follows_stays(text, cleaned):
    cleaned = cleaned or "`https://x.example.com/a` in `r2.md (only on the first machine)`"
    assert clean(text, PLACES)[0] == cleaned
    assert clean(cleaned, PLACES) == (cleaned, 0)


@pytest.mark.parametrize(
    "text",
    [
        "https://git.example.com/g/p/-/merge_requests/1 https://app.example.com/#/users/3",
        "https://m.example.com/@ana/x https://cdn.example.com/react@18.2.0/index.js",
        "https://example.org/wiki/Foo_(bar)",
        "ssh://git@example.com/r.git git@example.com:o/r.git",
        "Claude Code reads CLAUDE.md on claude/records-2",
        "docker run -u 1000:1000 x and 3/4 of A-1/b",
        "~~old~~ @dataclass pkg@1.2.3",
    ],
)
def test_text_that_only_looks_private_stays(text):
    assert clean(text, PLACES) == (text, 0)


def test_an_accounts_name_goes_beside_a_mark_and_a_branch_can_be_cleaned_without_them():
    assert clean("ana-work agent_ana-work_1 bananana-work", PLACES) == ("(account) agent_(account)_1 bananana-work", 2)
    assert clean("ana-work/t-1-x", PLACES.for_branch) == ("ana-work/t-1-x", 0)
    assert clean("ana-work /home/bob/x", PLACES.for_branch) == ("ana-work (local path)", 1)


def test_a_login_goes_whatever_its_scheme_and_its_password():
    schemes = ["http", "https", "postgres", "postgresql+asyncpg", "mongodb+srv", "redis", "amqp", "ssh", "smb", "mssql"]
    hosts = ["db:5432/app", "db.example.com/x", "10.0.0.1:27017,h2:27017/x"]
    left = []
    for scheme, user, held, host in itertools.product(schemes, ["app", "", "a@b.example"], ['"{}"', "U={}"], hosts):
        for char in [*map(chr, range(33, 127)), *"\u00e9\u2013\u2014\u2026\u201c\u00bb\u2192\u4e2d\uff0c"]:
            for word in (f"Zk{char}Qab", f"{char}ZkQab", f"ZkQab{char}", f"12{char}ZkQab", f"Zk{char}{char}Q@ab"):
                if scheme.startswith(("http", "ssh")) and word[:3] in ("12/", "12?", "12#"):
                    continue  # to its client that is a host and its port
                made = clean(held.format(f"{scheme}://{user}:{word}@{host}"), PLACES)[0]
                left += [(scheme, word, made)] if re.search("Zk|Q@?ab", made) or host not in made else []
    assert not left, f"{len(left)} of them, such as {left[:4]}"


@pytest.mark.parametrize("held", ["{}", "url={}", "'{}'", "({})", "<{}>", "\u201c{}\u201d", '{{"u":"{}","n":1}}'])
@pytest.mark.parametrize(
    "scheme", ["ftp", "ldaps", "nats", "socks5h", "jdbc:mysql", "git+https", "clickhouse+native", ""]
)
@pytest.mark.parametrize(
    "word", ["qR7#vX|kM", "qR7`,vX)kM", "/qR7?vX@kM/", "qR7\u2192vX\u00bb;kM", "\\qR7&vX[kM]", "77/qR7~vX%kM"]
)
def test_no_part_of_a_password_stays_whatever_stands_around_its_address(held, scheme, word):
    made, times = clean("use " + held.format(f"{scheme}://ana:{word}@db:9000/app") + " then", PLACES)
    assert (made, times) == ("use " + held.format(f"{scheme}://db:9000/app") + " then", 1)


@pytest.mark.parametrize(
    "text",
    [
        *(
            "oci://registry:5000/x@sha256:" + "0a" * 32,
            "http://api:8080/x@v1.4",
            "git+https://git.example.com/a.git@v2.0.1",
        ),
        *("ws://localhost:9222/x@1", "redis://10.0.0.1:6379/0?x=a@b", "https:\\/\\/m.example.com:8443\\/x@v1"),
        *("<redis://db:6379>,@bob", "docker run -itu 1000:1000 x", "chown -hu root:root x", "grep -nu one:two"),
        *("ssh://git@host:22/x@v1", "ssh://git@git.example.com/acme/api.git", "https://host.example.com:8443/x@v1"),
        *(
            "http://localhost:3000/@bob",
            "https://m.example.com/@ana/x",
            "https://cdn.example.com/react@18.2.0/index.js",
        ),
        *("redis://db:6379/0", "s3://bucket/x@y", '{"u":"redis://db:6379","m":"a","x":"@y"}'),
        *("https://a.example/x,https://b.example/y@2", "key=lambda kv: -sum(kv[1].values()))[:8]"),
    ],
)
def test_an_address_without_a_password_stays(text):
    assert clean(text, PLACES) == (text, 0)


@pytest.mark.parametrize(
    "text",
    [
        "curl -sSu bob:hunter22pw x",
        "curl -U bob:hunter22pw x",
        "curl --proxy-user bob:hunter22pw x",
        "PW=hunter22pw",
        "DBPASS=hunter22pw",
        "/net/home/bobby/x",
        "/nas/users/bobby/x",
    ],
)
def test_more_forms_of_a_login_and_a_home_go(text):
    made = clean(text, PLACES)[0]
    assert "hunter22pw" not in made and "bobby" not in made


@pytest.mark.parametrize(
    "host", ["v7.2:6379/0", "v7.2/0", "v1.2.example.com/x", "v2.1.db.example.com:5432/app", "sha256.example.com/x"]
)
@pytest.mark.parametrize("scheme", ["https", "postgres", "redis"])
def test_a_host_that_starts_like_a_version_ends_a_login(scheme, host):
    for word in ("Zk3x9Qab", "Zk3x/9Qab"):
        assert clean(f"{scheme}://bob:{word}@{host}", PLACES)[0] == f"{scheme}://{host}"


def test_a_long_credential_goes_to_its_end():
    assert clean("token=" + "aZ3x9Q" * 5_000 + " then", PLACES)[0] == "token=(credential) then"


SHAPES = ["{}", "https://a.example/x{}", "'/home/a b{}", "password: {} = x"]
UNITS = [
    *(")", ",", ":", ".", "@", "/", "\\", "-", "=", "~", "`", "x", "\ue000", " A", " a", "a.", "A ", "/a", "\\n", "a@"),
    *("https://a:", "\u201c/home/a ", "token=", "a://", "'/home/a", "-----BEGIN PRIVATE KEY-----", "/home/a B ", "%2F"),
    *("http://token=a", "/home/", "https://a.example/b,", "redis://a:b,", "x://a:", '"u":"redis://db:1",'),
    *(" - A/", "/srv/scratch/T-1/a ", "password: a ", "token='", "C:\\a b", "/home/a A.bc "),
]


def test_a_long_text_of_any_shape_is_cleaned_in_time():
    code = (
        "import time; from sy_tools.cleaning import *; from sy_tools.tests.test_cleaning import *\n"
        "for shape in SHAPES:\n for unit in UNITS:\n"
        "  start = time.monotonic(); clean(shape.replace('{}', unit * (20_000 // len(unit))), PLACES)\n"
        "  took = time.monotonic() - start\n"
        "  if took > 1.5: print(repr(shape), repr(unit), round(took, 1), flush=True)\n"
    )
    done = subprocess.run(["python", "-c", code], cwd=config.plugin_root(), timeout=300, capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (0, ""), done.stderr


@pytest.mark.parametrize(
    "text",
    ["Bearer " + "ab/" * 22 + "zZ9zZ8", "Cookie: a=" + "a" * 40_000, "npm_" * 30_000 + "a"],
    ids=lambda text: text[:6],
)
def test_what_opens_like_a_token_is_told_from_words_in_time(text):
    start = time.process_time()
    without_named_values(without_known_credentials(text))
    assert time.process_time() - start < 1.5
