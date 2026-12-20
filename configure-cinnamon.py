#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
#
# configure-cinnamon.py - apply or reset personal Cinnamon preferences on Linux Mint.
#
# Safe to run repeatedly. Settings are persisted via dconf/GSettings and applet
# JSON files; when a Cinnamon session is running, changes are also pushed to the
# live session so they take effect immediately.

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NoReturn

CINNAMON_BUS_NAME = "org.Cinnamon"
CINNAMON_OBJECT_PATH = "/org/Cinnamon"
SPICES_DIR = (
    Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "cinnamon" / "spices"
)
WORKSPACE_COUNT = 8

CINNAMON_SCHEMA = "org.cinnamon"
WM_PREFS_SCHEMA = "org.cinnamon.desktop.wm.preferences"
WM_KEYBINDINGS_SCHEMA = "org.cinnamon.desktop.keybindings.wm"
GROUPED_WINDOW_LIST_UUID = "grouped-window-list@cinnamon.org"

APPLETS_DIR = Path("/usr/share/cinnamon/applets")


class ConfigError(Exception):
    """A user-facing configuration error."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def fail(message: str, code: int = 1) -> NoReturn:
    raise ConfigError(message, code)


def log(message: str) -> None:
    print(f"  {message}")


def warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def print_usage(program: str) -> None:
    print(f"""Usage: {program} [--reset]

Apply personal Cinnamon preferences. With no options, applies the preferences
listed in README.md.

Options:
  --reset      Reset the settings managed by this script to Cinnamon defaults
  -h, --help   Show this help""")


def require_commands(*commands: str) -> None:
    for command in commands:
        if shutil.which(command) is None:
            fail(f"required command not found: {command}")


def require_schema(schema: str) -> None:
    result = subprocess.run(
        ["gsettings", "list-schemas"],
        capture_output=True,
        text=True,
        check=True,
    )
    if schema not in result.stdout.splitlines():
        fail(f"GSettings schema not found: {schema}")


# Cinnamon applet settings are stored per instance in
#   $XDG_CONFIG_HOME/cinnamon/spices/<uuid>/<instance>.json
# (defaulting to ~/.config when XDG_CONFIG_HOME is unset or empty).
# Instance IDs come from the enabled-applets list, where each entry looks like:
# panel1:left:3:grouped-window-list@cinnamon.org:2


def get_applet_instances(uuid: str) -> list[str]:
    result = subprocess.run(
        ["gsettings", "get", CINNAMON_SCHEMA, "enabled-applets"],
        capture_output=True,
        text=True,
        check=True,
    )
    raw = result.stdout.strip()
    if raw.startswith("@as "):
        raw = raw[4:].strip()
    try:
        entries = ast.literal_eval(raw)
    except (SyntaxError, ValueError) as exc:
        fail(f"could not parse enabled-applets list: {exc}", code=2)
    if not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
        fail("enabled-applets list is not a list of strings", code=2)
    instances = []
    for entry in entries:
        parts = entry.split(":")
        if len(parts) >= 2 and parts[-2] == uuid:
            instances.append(parts[-1])
    return instances


# Instances that are enabled now, plus any instance with a saved config file
# (useful when resetting an applet that has since been removed from the panel).
def get_applet_instances_with_config(uuid: str) -> list[str]:
    instances = set(get_applet_instances(uuid))
    applet_dir = SPICES_DIR / uuid
    if applet_dir.is_dir():
        for path in applet_dir.glob("*.json"):
            if path.name.startswith("."):
                continue
            if path.is_file():
                instances.add(path.name[: -len(".json")])
    return sorted(instances)


def load_applet_schema(uuid: str) -> tuple[Path, str, str | None, dict]:
    """Load an applet's settings schema, applying settings-override.json.

    Returns the schema path, raw schema text, raw override text (or None), and
    the merged schema dictionary.
    """
    schema_path = APPLETS_DIR / uuid / "settings-schema.json"
    try:
        schema_text = schema_path.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"cannot read applet settings schema {schema_path}: {exc.strerror}")
    try:
        template = json.loads(schema_text)
    except json.JSONDecodeError as exc:
        fail(f"cannot parse applet settings schema {schema_path}: {exc}")
    if not isinstance(template, dict):
        fail(f"applet settings schema {schema_path} is not a JSON object")

    override_path = schema_path.parent / "settings-override.json"
    override_text = None
    if override_path.exists():
        try:
            override_text = override_path.read_text(encoding="utf-8")
        except OSError as exc:
            fail(f"cannot read applet settings override {override_path}: {exc.strerror}")
        try:
            override = json.loads(override_text)
        except json.JSONDecodeError as exc:
            fail(f"cannot parse applet settings override {override_path}: {exc}")
        if not isinstance(override, dict):
            fail(f"applet settings override {override_path} is not a JSON object")

        # Match Cinnamon's _loadTemplate merge semantics.
        for name, props in override.items():
            if not isinstance(props, dict):
                template[name] = props
            elif "override-props" in props:
                if not isinstance(template.get(name), dict):
                    fail(
                        f"applet settings override for {name!r} has no base setting "
                        f"in {schema_path}"
                    )
                for prop, prop_value in props.items():
                    if prop != "override-props":
                        template[name][prop] = prop_value
            else:
                template[name] = props
    return schema_path, schema_text, override_text, template


# Write a single key/value into an applet settings JSON file.
# Creates the file from the applet schema (including its __md5__ checksum) if
# it does not exist yet. Updates existing files atomically and preserves their
# permission bits.
def write_applet_setting(uuid: str, instance: str, key: str, value) -> None:
    applet_dir = SPICES_DIR / uuid
    path = applet_dir / f"{instance}.json"

    try:
        applet_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        fail(f"cannot create directory {applet_dir}: {exc.strerror}")

    schema_path, schema_text, override_text, template = load_applet_schema(uuid)

    if key not in template:
        fail(f"setting {key!r} not found in {schema_path}")
    if not isinstance(template[key], dict):
        fail(f"setting {key!r} in {schema_path} is not an object")

    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except OSError as exc:
            fail(f"cannot read applet settings file {path}: {exc.strerror}")
        except json.JSONDecodeError as exc:
            fail(f"cannot parse applet settings file {path}: {exc} (fix or remove it, then retry)")
        if not isinstance(data, dict):
            fail(f"applet settings file {path} is not a JSON object (fix or remove it, then retry)")
        mode = path.stat().st_mode & 0o777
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

    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


# Read an applet setting's default value from its schema (after applying any
# settings-override.json).
def get_applet_default_value(uuid: str, key: str):
    schema_path, _schema_text, _override_text, template = load_applet_schema(uuid)
    entry = template.get(key)
    if not isinstance(entry, dict) or "default" not in entry:
        fail(f"no default for {key!r} in {schema_path}")
    return entry["default"]


# Notify the running Cinnamon session that an applet setting changed so the
# applet reacts immediately (its settings callback runs). The live D-Bus
# update does not persist to disk itself, so the caller still writes the file.
# Call only for currently enabled instances: updating an unknown instance logs
# a warning and still succeeds. Returns False when no Cinnamon session is
# present or the call fails.
def notify_applet_setting(uuid: str, instance: str, key: str, value_json: str) -> bool:
    try:
        owner = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.DBus",
                "--object-path",
                "/org/freedesktop/DBus",
                "--method",
                "org.freedesktop.DBus.NameHasOwner",
                CINNAMON_BUS_NAME,
            ],
            capture_output=True,
            check=False,
            text=True,
        )
    except OSError:
        return False
    if owner.returncode != 0 or "true" not in owner.stdout:
        return False

    try:
        result = subprocess.run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                CINNAMON_BUS_NAME,
                "--object-path",
                CINNAMON_OBJECT_PATH,
                "--method",
                "org.Cinnamon.updateSetting",
                uuid,
                instance,
                key,
                value_json,
            ],
            check=False,
            stdout=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return result.returncode == 0


# Apply one setting to one applet instance. When notify is True and Cinnamon is
# running, notify before writing the file so a pending debounced applet save
# writes the new value from memory instead of overwriting ours with the stale
# value.
def update_applet_instance(uuid: str, instance: str, key: str, value, notify: bool = True) -> None:
    value_json = json.dumps(value)
    live = False
    if notify and notify_applet_setting(uuid, instance, key, value_json):
        live = True
    write_applet_setting(uuid, instance, key, value)
    if live:
        log(f"{uuid} (instance {instance}): {key} = {value_json} (applied live)")
    elif notify:
        log(
            f"{uuid} (instance {instance}): {key} = {value_json} "
            "(saved; takes effect on next login)"
        )
    else:
        log(
            f"{uuid} (instance {instance}): {key} = {value_json} "
            "(saved; applet not enabled, takes effect when loaded)"
        )


def set_applet_setting_all_instances(uuid: str, key: str, value) -> None:
    instances = get_applet_instances(uuid)
    if not instances:
        warn(f"applet {uuid} is not enabled in this session; skipping")
        return
    for instance in instances:
        update_applet_instance(uuid, instance, key, value)


def reset_applet_setting_all_instances(uuid: str, key: str) -> None:
    default_value = get_applet_default_value(uuid, key)
    enabled_instances = set(get_applet_instances(uuid))
    instances = get_applet_instances_with_config(uuid)
    if not instances:
        log(f"{uuid}: no saved settings to reset")
        return
    for instance in instances:
        update_applet_instance(uuid, instance, key, default_value, instance in enabled_instances)


# Set a keybinding list in a GSettings schema. JSON encoding keeps the
# generated GVariant valid; an empty list becomes the empty string array.
# Cinnamon's keybinding manager reacts to GSettings changes immediately.
def set_keybinding(schema: str, key: str, bindings: list[str]) -> None:
    gvariant = "@as []" if not bindings else json.dumps(bindings, ensure_ascii=False)
    subprocess.run(["gsettings", "set", schema, key, gvariant], check=True)


# Reset a GSettings key to its Cinnamon schema default.
def reset_gsettings_key(schema: str, key: str) -> None:
    subprocess.run(["gsettings", "reset", schema, key], check=True)
    result = subprocess.run(
        ["gsettings", "get", schema, key],
        capture_output=True,
        text=True,
        check=True,
    )
    value = result.stdout.rstrip("\n")
    log(f"{key} = {value} (Cinnamon default)")


# --- Preferences ------------------------------------------------------------


# Grouped Window List: turn off the Super+<number> shortcut to switch/open apps.
def configure_grouped_window_list() -> None:
    print("Grouped Window List:")
    set_applet_setting_all_instances(GROUPED_WINDOW_LIST_UUID, "super-num-hotkeys", False)


# Workspaces: use a fixed total of WORKSPACE_COUNT workspaces.
def configure_workspace_count() -> None:
    print("Workspaces:")
    subprocess.run(
        ["gsettings", "set", WM_PREFS_SCHEMA, "num-workspaces", str(WORKSPACE_COUNT)],
        check=True,
    )
    log(f"num-workspaces = {WORKSPACE_COUNT}")


# Workspaces (Direct Navigation): Super+<n> switches to workspace n and
# Super+Shift+<n> moves the focused window to workspace n, for
# n = 1..WORKSPACE_COUNT.
def configure_workspace_shortcuts() -> None:
    print("Keyboard shortcuts (Workspaces > Direct Navigation / Move window to workspace):")
    for i in range(1, WORKSPACE_COUNT + 1):
        set_keybinding(WM_KEYBINDINGS_SCHEMA, f"switch-to-workspace-{i}", [f"<Super>{i}"])
        log(f"switch-to-workspace-{i} = <Super>{i}")
        set_keybinding(WM_KEYBINDINGS_SCHEMA, f"move-to-workspace-{i}", [f"<Super><Shift>{i}"])
        log(f"move-to-workspace-{i} = <Super><Shift>{i}")


# --- Reset to Cinnamon defaults --------------------------------------------


def reset_grouped_window_list() -> None:
    print("Grouped Window List (reset to Cinnamon defaults):")
    reset_applet_setting_all_instances(GROUPED_WINDOW_LIST_UUID, "super-num-hotkeys")


def reset_workspace_count() -> None:
    print("Workspaces (reset to Cinnamon defaults):")
    reset_gsettings_key(WM_PREFS_SCHEMA, "num-workspaces")


def reset_workspace_shortcuts() -> None:
    print("Keyboard shortcuts (reset to Cinnamon defaults):")
    for i in range(1, WORKSPACE_COUNT + 1):
        reset_gsettings_key(WM_KEYBINDINGS_SCHEMA, f"switch-to-workspace-{i}")
        reset_gsettings_key(WM_KEYBINDINGS_SCHEMA, f"move-to-workspace-{i}")


def apply_all() -> None:
    configure_grouped_window_list()
    configure_workspace_count()
    configure_workspace_shortcuts()


def reset_all() -> None:
    reset_grouped_window_list()
    reset_workspace_count()
    reset_workspace_shortcuts()


def run(argv: list[str]) -> int:
    program = Path(sys.argv[0]).name
    if len(argv) > 1:
        fail("too many arguments (try --help)")

    arg = argv[0] if argv else ""
    if arg in ("-h", "--help"):
        print_usage(program)
        return 0
    if arg == "":
        mode = "apply"
    elif arg == "--reset":
        mode = "reset"
    else:
        fail(f"unknown option: {arg} (try --help)")

    require_commands("gsettings", "gdbus")
    require_schema(CINNAMON_SCHEMA)
    require_schema(WM_PREFS_SCHEMA)
    require_schema(WM_KEYBINDINGS_SCHEMA)

    if mode == "reset":
        reset_all()
    else:
        apply_all()
    return 0


def main() -> int:
    try:
        return run(sys.argv[1:])
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code
    except subprocess.CalledProcessError as exc:
        return exc.returncode or 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
