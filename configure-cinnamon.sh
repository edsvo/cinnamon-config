#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
#
# configure-cinnamon.sh - apply or reset personal Cinnamon preferences on Linux Mint.
#
# Safe to run repeatedly. Settings are persisted via dconf/GSettings and applet
# JSON files; when a Cinnamon session is running, changes are also pushed to the
# live session so they take effect immediately.

set -euo pipefail

CINNAMON_BUS_NAME="org.Cinnamon"
CINNAMON_OBJECT_PATH="/org/Cinnamon"
SPICES_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/cinnamon/spices"
WORKSPACE_COUNT=8

CINNAMON_SCHEMA="org.cinnamon"
WM_PREFS_SCHEMA="org.cinnamon.desktop.wm.preferences"
WM_KEYBINDINGS_SCHEMA="org.cinnamon.desktop.keybindings.wm"
GROUPED_WINDOW_LIST_UUID="grouped-window-list@cinnamon.org"

log()  { printf '  %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<EOF
Usage: $(basename "$0") [--reset]

Apply personal Cinnamon preferences. With no options, applies the preferences
listed in README.md.

Options:
  --reset      Reset the settings managed by this script to Cinnamon defaults
  -h, --help   Show this help
EOF
}

require_commands() {
    local cmd
    for cmd in "$@"; do
        command -v "$cmd" >/dev/null 2>&1 || die "required command not found: $cmd"
    done
}

require_schema() {
    gsettings list-schemas | grep -xF "$1" >/dev/null || die "GSettings schema not found: $1"
}

# Cinnamon applet settings are stored per instance in
#   $XDG_CONFIG_HOME/cinnamon/spices/<uuid>/<instance>.json
# The instance ids come from the enabled-applets list, where each entry looks
# like: panel1:left:3:grouped-window-list@cinnamon.org:2

get_applet_instances() {
    local uuid="$1"
    gsettings get org.cinnamon enabled-applets | python3 -c '
import ast, sys
uuid = sys.argv[1]
raw = sys.stdin.read().strip()
if raw.startswith("@as "):
    raw = raw[4:].strip()
try:
    entries = ast.literal_eval(raw)
except (SyntaxError, ValueError) as e:
    sys.stderr.write(f"error: could not parse enabled-applets list: {e}\n")
    sys.exit(2)
if not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
    sys.stderr.write("error: enabled-applets list is not a list of strings\n")
    sys.exit(2)
for entry in entries:
    parts = entry.split(":")
    if len(parts) >= 2 and parts[-2] == uuid:
        print(parts[-1])
' "$uuid"
}

# Instances that are enabled now, plus any instance with a saved config file
# (useful when resetting an applet that has since been removed from the panel).
get_applet_instances_with_config() {
    local uuid="$1"
    {
        get_applet_instances "$uuid"
        local f
        for f in "$SPICES_DIR/$uuid"/*.json; do
            [[ -f "$f" ]] || continue
            basename "$f" .json
        done
    } | sort -u
}

# Write a single key/value into an applet settings JSON file.
# Creates the file from the applet schema (including its __md5__ checksum) if
# it does not exist yet, and preserves the existing file mode on update.
write_applet_setting() {
    local uuid="$1" instance="$2" key="$3" value_json="$4"
    local dir="$SPICES_DIR/$uuid"
    local file="$dir/$instance.json"
    local schema="/usr/share/cinnamon/applets/$uuid/settings-schema.json"

    mkdir -p "$dir"
    python3 - "$file" "$schema" "$key" "$value_json" <<'PY'
import hashlib, json, os, sys, tempfile

path, schema_path, key, value_json = sys.argv[1:5]

def fail(message):
    sys.stderr.write("error: " + message + "\n")
    sys.exit(1)

try:
    value = json.loads(value_json)
except json.JSONDecodeError as e:
    fail(f"invalid JSON value {value_json!r}: {e}")

try:
    with open(schema_path, encoding="utf-8") as f:
        schema_text = f.read()
    template = json.loads(schema_text)
except OSError as e:
    fail(f"cannot read applet settings schema {schema_path}: {e.strerror}")
except json.JSONDecodeError as e:
    fail(f"cannot parse applet settings schema {schema_path}: {e}")

if not isinstance(template, dict):
    fail(f"applet settings schema {schema_path} is not a JSON object")

override_path = os.path.join(os.path.dirname(schema_path), "settings-override.json")
override_text = None
if os.path.exists(override_path):
    try:
        with open(override_path, encoding="utf-8") as f:
            override_text = f.read()
        override = json.loads(override_text)
    except OSError as e:
        fail(f"cannot read applet settings override {override_path}: {e.strerror}")
    except json.JSONDecodeError as e:
        fail(f"cannot parse applet settings override {override_path}: {e}")

    if not isinstance(override, dict):
        fail(f"applet settings override {override_path} is not a JSON object")

    # Match Cinnamon's _loadTemplate merge semantics.
    for name, props in override.items():
        if not isinstance(props, dict):
            template[name] = props
        elif "override-props" in props:
            if not isinstance(template.get(name), dict):
                fail(f"applet settings override for {name!r} has no base setting in {schema_path}")
            for prop, prop_value in props.items():
                if prop != "override-props":
                    template[name][prop] = prop_value
        else:
            template[name] = props

if key not in template:
    fail(f"setting {key!r} not found in {schema_path}")
if not isinstance(template[key], dict):
    fail(f"setting {key!r} in {schema_path} is not an object")

if os.path.exists(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        fail(f"cannot read applet settings file {path}: {e.strerror}")
    except json.JSONDecodeError as e:
        fail(f"cannot parse applet settings file {path}: {e} (fix or remove it, then retry)")
    if not isinstance(data, dict):
        fail(f"applet settings file {path} is not a JSON object (fix or remove it, then retry)")
    mode = os.stat(path).st_mode & 0o777
else:
    data = template
    for prop in data.values():
        if isinstance(prop, dict) and "type" in prop and "default" in prop:
            prop["value"] = prop["default"]

    # Match Cinnamon's XletSettingsBase._loadTemplate checksum computation.
    checksum = hashlib.md5(schema_text.encode("utf-8")).hexdigest()
    if override_text is not None:
        checksum += hashlib.md5(override_text.encode("utf-8")).hexdigest()
    data["__md5__"] = checksum
    mode = 0o644

if key not in data:
    prop = dict(template[key])
    prop["value"] = prop.get("default")
    data[key] = prop

if not isinstance(data[key], dict):
    fail(f"setting {key!r} in {path} is not an object (fix or remove it, then retry)")
data[key]["value"] = value

fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".json")
try:
    os.fchmod(fd, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
    os.replace(tmp, path)
except BaseException:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PY
}

# Read an applet setting's default value from its schema as JSON.
get_applet_default_value_json() {
    local uuid="$1" key="$2"
    local schema="/usr/share/cinnamon/applets/$uuid/settings-schema.json"
    python3 - "$schema" "$key" <<'PY'
import json, os, sys

schema_path, key = sys.argv[1:3]
try:
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
except OSError as e:
    sys.stderr.write(f"error: cannot read applet settings schema {schema_path}: {e.strerror}\n")
    sys.exit(1)
except json.JSONDecodeError as e:
    sys.stderr.write(f"error: cannot parse applet settings schema {schema_path}: {e}\n")
    sys.exit(1)

if not isinstance(schema, dict):
    sys.stderr.write(f"error: applet settings schema {schema_path} is not a JSON object\n")
    sys.exit(1)

override_path = os.path.join(os.path.dirname(schema_path), "settings-override.json")
if os.path.exists(override_path):
    try:
        with open(override_path, encoding="utf-8") as f:
            override = json.load(f)
    except OSError as e:
        sys.stderr.write(f"error: cannot read applet settings override {override_path}: {e.strerror}\n")
        sys.exit(1)
    except json.JSONDecodeError as e:
        sys.stderr.write(f"error: cannot parse applet settings override {override_path}: {e}\n")
        sys.exit(1)

    if not isinstance(override, dict):
        sys.stderr.write(f"error: applet settings override {override_path} is not a JSON object\n")
        sys.exit(1)

    for name, props in override.items():
        if not isinstance(props, dict):
            schema[name] = props
        elif "override-props" in props:
            if not isinstance(schema.get(name), dict):
                sys.stderr.write(f"error: applet settings override for {name!r} has no base setting in {schema_path}\n")
                sys.exit(1)
            for prop, prop_value in props.items():
                if prop != "override-props":
                    schema[name][prop] = prop_value
        else:
            schema[name] = props

entry = schema.get(key)
if not isinstance(entry, dict) or "default" not in entry:
    sys.stderr.write(f"error: no default for {key!r} in {schema_path}\n")
    sys.exit(1)

print(json.dumps(entry["default"]))
PY
}

# Notify the running Cinnamon session that an applet setting changed so the
# applet reacts immediately (its settings callback runs). Cinnamon's
# remoteUpdate does not persist to disk itself, so the caller still writes the
# file. Call only for currently-enabled instances: updateSetting logs a
# warning and still succeeds for unknown instances. Returns non-zero when no
# Cinnamon session is present or the call fails.
notify_applet_setting() {
    local uuid="$1" instance="$2" key="$3" value_json="$4"
    if ! gdbus call --session --dest org.freedesktop.DBus \
            --object-path /org/freedesktop/DBus \
            --method org.freedesktop.DBus.NameHasOwner "$CINNAMON_BUS_NAME" \
            2>/dev/null | grep -F true >/dev/null; then
        return 1
    fi
    gdbus call --session --dest "$CINNAMON_BUS_NAME" \
        --object-path "$CINNAMON_OBJECT_PATH" \
        --method org.Cinnamon.updateSetting \
        "$uuid" "$instance" "$key" "$value_json" >/dev/null
}

# Apply one setting to one applet instance. When notify is 1 and Cinnamon is
# running, notify before writing the file: if the running applet has a
# debounced save pending, it will then write the new value from memory rather
# than overwriting ours with the stale value.
update_applet_instance() {
    local uuid="$1" instance="$2" key="$3" value_json="$4" notify="${5:-1}"
    local live=0
    if [[ "$notify" == "1" ]] && notify_applet_setting "$uuid" "$instance" "$key" "$value_json"; then
        live=1
    fi
    write_applet_setting "$uuid" "$instance" "$key" "$value_json"
    if (( live )); then
        log "$uuid (instance $instance): $key = $value_json (applied live)"
    elif [[ "$notify" == "1" ]]; then
        log "$uuid (instance $instance): $key = $value_json (saved; takes effect on next login)"
    else
        log "$uuid (instance $instance): $key = $value_json (saved; applet not enabled, takes effect when loaded)"
    fi
}

set_applet_setting_all_instances() {
    local uuid="$1" key="$2" value_json="$3"
    local instances
    instances="$(get_applet_instances "$uuid")"
    if [[ -z "$instances" ]]; then
        warn "applet $uuid is not enabled in this session; skipping"
        return 0
    fi
    local instance
    while IFS= read -r instance; do
        update_applet_instance "$uuid" "$instance" "$key" "$value_json"
    done <<< "$instances"
}

reset_applet_setting_all_instances() {
    local uuid="$1" key="$2"
    local default_json
    default_json="$(get_applet_default_value_json "$uuid" "$key")"
    local enabled_instances
    enabled_instances="$(get_applet_instances "$uuid")"
    local instances
    instances="$(get_applet_instances_with_config "$uuid")"
    if [[ -z "$instances" ]]; then
        log "$uuid: no saved settings to reset"
        return 0
    fi
    local instance notify
    while IFS= read -r instance; do
        notify=0
        if grep -qxF "$instance" <<< "$enabled_instances"; then
            notify=1
        fi
        update_applet_instance "$uuid" "$instance" "$key" "$default_json" "$notify"
    done <<< "$instances"
}

# Set a keybinding in a GSettings schema. Remaining args are accelerator
# strings, e.g. set_keybinding <schema> <key> '<Super>1'. JSON string escaping
# keeps the generated GVariant valid; no bindings becomes the empty string
# array. Cinnamon's keybinding manager reacts to GSettings changes immediately.
set_keybinding() {
    local schema="$1" key="$2"
    shift 2
    local gvariant
    gvariant="$(python3 -c '
import json, sys
bindings = sys.argv[1:]
print("@as []" if not bindings else json.dumps(bindings, ensure_ascii=False))
' "$@")"
    gsettings set "$schema" "$key" "$gvariant"
}

# Reset a GSettings key to its Cinnamon schema default.
reset_gsettings_key() {
    local schema="$1" key="$2"
    gsettings reset "$schema" "$key"
    log "$key = $(gsettings get "$schema" "$key") (Cinnamon default)"
}

# --- Preferences ------------------------------------------------------------

# Grouped Window List: turn off the Super+<number> shortcut to switch/open apps.
configure_grouped_window_list() {
    echo "Grouped Window List:"
    set_applet_setting_all_instances \
        "$GROUPED_WINDOW_LIST_UUID" \
        "super-num-hotkeys" \
        "false"
}

# Workspaces: use a fixed total of WORKSPACE_COUNT workspaces.
configure_workspace_count() {
    echo "Workspaces:"
    gsettings set "$WM_PREFS_SCHEMA" num-workspaces "$WORKSPACE_COUNT"
    log "num-workspaces = $WORKSPACE_COUNT"
}

# Workspaces (Direct Navigation): Super+<n> switches to workspace n and
# Super+Shift+<n> moves the focused window to workspace n, for
# n = 1..WORKSPACE_COUNT.
configure_workspace_shortcuts() {
    echo "Keyboard shortcuts (Workspaces > Direct Navigation / Move window to workspace):"
    local i
    for i in $(seq 1 "$WORKSPACE_COUNT"); do
        set_keybinding "$WM_KEYBINDINGS_SCHEMA" "switch-to-workspace-$i" "<Super>$i"
        log "switch-to-workspace-$i = <Super>$i"
        set_keybinding "$WM_KEYBINDINGS_SCHEMA" "move-to-workspace-$i" "<Super><Shift>$i"
        log "move-to-workspace-$i = <Super><Shift>$i"
    done
}

# --- Reset to Cinnamon defaults --------------------------------------------

reset_grouped_window_list() {
    echo "Grouped Window List (reset to Cinnamon defaults):"
    reset_applet_setting_all_instances "$GROUPED_WINDOW_LIST_UUID" "super-num-hotkeys"
}

reset_workspace_count() {
    echo "Workspaces (reset to Cinnamon defaults):"
    reset_gsettings_key "$WM_PREFS_SCHEMA" num-workspaces
}

reset_workspace_shortcuts() {
    echo "Keyboard shortcuts (reset to Cinnamon defaults):"
    local i
    for i in $(seq 1 "$WORKSPACE_COUNT"); do
        reset_gsettings_key "$WM_KEYBINDINGS_SCHEMA" "switch-to-workspace-$i"
        reset_gsettings_key "$WM_KEYBINDINGS_SCHEMA" "move-to-workspace-$i"
    done
}

apply_all() {
    configure_grouped_window_list
    configure_workspace_count
    configure_workspace_shortcuts
}

reset_all() {
    reset_grouped_window_list
    reset_workspace_count
    reset_workspace_shortcuts
}

main() {
    if (( $# > 1 )); then
        die "too many arguments (try --help)"
    fi

    local mode="apply"
    case "${1:-}" in
        "") ;;
        --reset) mode="reset" ;;
        -h|--help) usage; return 0 ;;
        *) die "unknown option: $1 (try --help)" ;;
    esac

    require_commands python3 gsettings gdbus
    require_schema "$CINNAMON_SCHEMA"
    require_schema "$WM_PREFS_SCHEMA"
    require_schema "$WM_KEYBINDINGS_SCHEMA"

    if [[ "$mode" == "reset" ]]; then
        reset_all
    else
        apply_all
    fi
}

main "$@"
