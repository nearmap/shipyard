#!/usr/bin/env bash
# Run a pixi subcommand against this plugin's manifest, with the environment detached to local disk:
#   plugin_pixi.sh run sy-server       (how `.mcp.json` starts the server)
#   plugin_pixi.sh install --locked    (how `install.sh` pre-warms it)
#
# The plugin directory can sit on a network filesystem (wherever `~/.claude` lives), where writing a
# ~7k-file environment after each update takes minutes and every server start pays for slow imports. So
# the first run writes `detached-environments` into this checkout's own `.pixi/config.toml`, and from then
# on any `pixi ... --manifest-path <plugin>/pyproject.toml` builds and reads its environment under
# ${XDG_CACHE_HOME:-$HOME/.cache}/shipyard/pixi-envs. Project-local only: the same key in pixi's global
# config would move every other project's environment out of its `.pixi/envs` too.
set -euo pipefail

# The script's own checkout, never an inherited CLAUDE_PLUGIN_ROOT, which can name another plugin version.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

main() {
    (( $# )) || { echo "usage: plugin_pixi.sh <pixi subcommand> [args...]" >&2; return 64; }
    local cache="${XDG_CACHE_HOME:-$HOME/.cache}/shipyard/pixi-envs"
    [[ "$cache" == /* ]] || { echo "plugin_pixi.sh: env cache '$cache' is not an absolute path" >&2; return 1; }
    write_config "$cache"
    # Pruning only reclaims disk, so a failure is reported and the command still runs. A background job
    # because `set -e` is switched off inside an `if`/`||` condition, and with it the function's own checks.
    prune_envs "$cache" &
    wait $! || echo "plugin_pixi.sh: pruning stale environments in $cache failed; continuing" >&2
    local subcommand="$1"; shift
    exec pixi "$subcommand" --manifest-path "$ROOT/pyproject.toml" "$@"
}

write_config() {
    local cache="$1" config="$ROOT/.pixi/config.toml"
    [[ -e "$config" ]] && return 0
    [[ "$cache" != *[\"\\]* ]] || { echo "plugin_pixi.sh: cannot write '$cache' as a TOML string" >&2; return 1; }
    mkdir -p "$ROOT/.pixi"
    printf 'detached-environments = "%s"\n' "$cache" > "$config.$$"
    mv "$config.$$" "$config"
}

# pixi names each project's entry `<name>-<hash of its path>` and records the manifest each environment
# came from in `envs/<env>/conda-meta/pixi`. An entry goes only when it has at least one such record and
# every recorded manifest is gone: an entry without one may be mid-install, and is kept.
prune_envs() {
    local cache="$1" entry record manifest gone
    [[ -d "$cache" ]] || return 0
    for entry in "$cache"/*/; do
        [[ -d "$entry" ]] || continue
        gone=""
        for record in "$entry"envs/*/conda-meta/pixi; do
            [[ -f "$record" ]] || { gone=""; break; }
            manifest="$(sed -n 's/^ *"manifest_path": "\([^"\\]*\)",\{0,1\}$/\1/p' "$record")"
            if [[ "$manifest" != /* || -e "$manifest" ]]; then gone=""; break; fi
            gone=1
        done
        if [[ -n "$gone" ]]; then rm -rf -- "$entry"; fi
    done
}

main "$@"
