#!/usr/bin/env bash
# Run a pixi subcommand against this plugin's manifest, with the environment detached to local disk:
#   plugin_pixi.sh run sy-server       (how `.mcp.json` starts the server)
#   plugin_pixi.sh install --locked    (how `install.sh` pre-warms it)
#
# The plugin directory can sit on a network filesystem (wherever `~/.claude` lives), where writing a
# ~7k-file environment after each update takes minutes and every server start pays for slow imports. So
# the first run puts `detached-environments` into this checkout's own `.pixi/config.toml`, and from then
# on any `pixi ... --manifest-path <plugin>/pyproject.toml` builds and reads its environment under
# ${XDG_CACHE_HOME:-$HOME/.cache}/shipyard/pixi-envs. Project-local only: the same key in pixi's global
# config would move every other project's environment out of its `.pixi/envs` too. A later run keeps the
# key, except that a `<base>/shipyard/pixi-envs` value whose `<base>` is gone (a first run under a since
# removed HOME) is re-pointed to the current cache; any other value is never changed. A missing `<base>` under
# an empty or unsearchable directory is kept, since a filesystem that is not mounted looks the same.
#
# Each run then prunes the `.../shipyard/pixi-envs` directory the config names, never another. pixi names
# an entry `<name>-<hash of its path>` and records the manifest each environment came from in
# `envs/<env>/conda-meta/pixi`. An entry goes only when every recorded manifest's directory is absent from
# a parent directory that is searchable, so an unreadable, unrecorded or mid-install entry is kept, and so
# is one whose parent went too (a whole marketplace removed).
# Pruning only reclaims disk: a failure is reported and the command still runs. It runs as a background
# job because `set -e` is off inside an `if`/`||` condition.
set -euo pipefail

# The script's own checkout, never an inherited CLAUDE_PLUGIN_ROOT, which can name another plugin version.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$ROOT/.pixi/config.toml"
KEY_LINE="^[[:space:]]*[\"']?detached-environments[\"']?[[:space:]]*="

main() {
    (( $# )) || { echo "usage: plugin_pixi.sh <pixi subcommand> [args...]" >&2; return 64; }
    local base cache
    base="$(cache_base)"
    write_config "$base/shipyard/pixi-envs"
    repoint_if_gone "$base/shipyard/pixi-envs"
    cache="$(sed -n 's/^detached-environments = "\(\/[^"\\]*\/shipyard\/pixi-envs\)"$/\1/p' "$CONFIG")"
    if [[ -n "$cache" ]]; then
        warn_if_network "$cache"
        prune_envs "$cache" &
        wait $! || echo "plugin_pixi.sh: pruning stale environments in $cache failed; continuing" >&2
    fi
    local subcommand="$1"; shift
    # The PATH before pixi activates: a worker the server launches runs with this one, not the server's own.
    export SHIPYARD_LAUNCH_PATH="$PATH"
    exec pixi "$subcommand" --manifest-path "$ROOT/pyproject.toml" "$@"
}

cache_base() {
    if [[ "${XDG_CACHE_HOME:-}" == /* ]]; then echo "$XDG_CACHE_HOME"; return; fi
    [[ "${HOME:-}" == /* ]] || { echo "plugin_pixi.sh: neither XDG_CACHE_HOME nor HOME is absolute" >&2; return 1; }
    echo "$HOME/.cache"
}

warn_if_network() {
    local dir="$1" fs
    until [[ -e "$dir" ]]; do dir="${dir%/*}"; dir="${dir:-/}"; done
    # The mount table, not statfs, names a FUSE subtype (fuse.sshfs); without findmnt (macOS) nothing is said.
    fs="$(findmnt -n -o FSTYPE -T "$dir" 2>/dev/null)" || return 0
    case "$fs" in
        nfs* | cifs | smb* | fuse.sshfs | 9p | v9fs | afs | ceph | lustre | gpfs)
            echo "plugin_pixi.sh: $1 is on $fs, a network filesystem, so the environment gains nothing from" \
                "detaching; point XDG_CACHE_HOME at a local directory and delete $CONFIG to move it" >&2 ;;
    esac
}

write_config() {
    local cache="$1" tmp="$CONFIG.$$" existed="" err
    [[ -e "$CONFIG" ]] && existed=1
    if [[ -z "$existed" ]] || ! grep -qE "$KEY_LINE" "$CONFIG"; then
        [[ "$cache" != *[\"\\]* ]] || { echo "plugin_pixi.sh: cannot write '$cache' as a TOML string" >&2; return 1; }
        mkdir -p "$ROOT/.pixi"
        printf 'detached-environments = "%s"\n' "$cache" > "$tmp"
        if [[ -n "$existed" ]]; then
            # First, not appended: a key after a `[table]` header would belong to that table.
            cat "$CONFIG" >> "$tmp"
            mv "$tmp" "$CONFIG"
        else
            # link(2) never replaces, so a concurrent first start that installed its file first wins.
            if ! err="$(ln "$tmp" "$CONFIG" 2>&1)" && [[ ! -e "$CONFIG" ]]; then
                err+="$(mv -n "$tmp" "$CONFIG" 2>&1)" || true
                if [[ ! -e "$CONFIG" ]]; then
                    echo "plugin_pixi.sh: cannot create $CONFIG: $err" >&2; rm -f "$tmp"; return 1
                fi
            fi
            rm -f "$tmp"
        fi
    fi
    # pixi ignores a config it cannot parse, a repeated key included, and silently builds in-tree instead.
    awk -v key="$KEY_LINE" '/^[[:space:]]*\[/ { table = 1 } $0 ~ key { n++; if (table) nested = 1 }
        END { exit !(n == 1 && !nested) }' "$CONFIG" \
        || { echo "plugin_pixi.sh: $CONFIG must set detached-environments once, before any table;" \
            "remove the duplicate line, or delete the file and restart" >&2; return 1; }
}

repoint_if_gone() {
    local cache="$1" tmp="$CONFIG.$$" pinned found
    pinned="$(sed -nE "s/$KEY_LINE[[:space:]]*(\"([^\"\\\\]*)\"|'([^']*)')[[:space:]]*\$/\\2\\3/p" "$CONFIG")"
    [[ "$pinned" == /*/shipyard/pixi-envs && "$pinned" != "$cache" && ! -e "${pinned%/shipyard/pixi-envs}" ]] \
        || return 0
    found="${pinned%/shipyard/pixi-envs}"
    until [[ -e "$found" ]]; do found="${found%/*}"; found="${found:-/}"; done
    if [[ ! -x "$found" || -z "$(ls -A "$found" 2>/dev/null)" ]]; then
        echo "plugin_pixi.sh: $pinned, which $CONFIG names, is missing under $found, which is empty or cannot be" \
            "searched, so it may only be unmounted; keeping it (delete $CONFIG to move the environment)" >&2
        return 0
    fi
    [[ "$cache" != *[\"\\]* ]] || { echo "plugin_pixi.sh: cannot write '$cache' as a TOML string" >&2; return 1; }
    { printf 'detached-environments = "%s"\n' "$cache"; awk -v key="$KEY_LINE" '$0 !~ key' "$CONFIG"; } > "$tmp"
    mv "$tmp" "$CONFIG"
    echo "plugin_pixi.sh: re-pointed detached-environments in $CONFIG from $pinned, which is gone, to $cache" >&2
}

prune_envs() {
    local cache="$1" entry record manifest owner gone
    [[ -d "$cache" ]] || return 0
    for entry in "$cache"/*/; do
        [[ -d "$entry" ]] || continue
        gone=""
        for record in "$entry"envs/*/conda-meta/pixi; do
            [[ -f "$record" ]] || { gone=""; break; }
            manifest="$(sed -n 's/^ *"manifest_path": "\([^"\\]*\)",\{0,1\}$/\1/p' "$record")"
            owner="${manifest%/*}"
            if [[ "$manifest" != /*/*/* || ! -d "${owner%/*}" || ! -x "${owner%/*}" || -e "$owner" ]]; then
                gone=""; break
            fi
            gone=1
        done
        if [[ -n "$gone" ]]; then rm -rf -- "$entry"; fi
    done
}

main "$@"
