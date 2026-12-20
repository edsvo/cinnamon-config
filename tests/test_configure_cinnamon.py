import contextlib
import hashlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "configure-cinnamon.py"


def load_script():
    spec = importlib.util.spec_from_file_location("configure_cinnamon", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load test target: {SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = load_script()


class BaseTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        spices_dir = self.tmp / "config" / "cinnamon" / "spices"
        applets_dir = self.tmp / "applets"
        for patcher in (
            patch.object(cc, "SPICES_DIR", spices_dir),
            patch.object(cc, "APPLETS_DIR", applets_dir),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def assert_config_error(self, code, message_part, func, *args, **kwargs):
        with self.assertRaises(cc.ConfigError) as ctx:
            func(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code)
        self.assertIn(message_part, str(ctx.exception))
        return ctx.exception

    def write_applet_schema(
        self, schema, override=None, override_text=None, uuid="test@example.com"
    ):
        applet_dir = cc.APPLETS_DIR / uuid
        applet_dir.mkdir(parents=True, exist_ok=True)
        schema_text = json.dumps(schema, indent=2)
        (applet_dir / "settings-schema.json").write_text(schema_text, encoding="utf-8")
        if override is not None:
            override_text = json.dumps(override)
        if override_text is not None:
            (applet_dir / "settings-override.json").write_text(override_text, encoding="utf-8")
        return uuid, applet_dir, schema_text, override_text


class SchemaTests(BaseTestCase):
    def test_load_schema_without_override(self):
        schema = {"flag": {"type": "checkbox", "default": True}}
        uuid, applet_dir, schema_text, _ = self.write_applet_schema(schema)

        schema_path, loaded_text, override_text, template = cc.load_applet_schema(uuid)

        self.assertEqual(schema_path, applet_dir / "settings-schema.json")
        self.assertEqual(loaded_text, schema_text)
        self.assertIsNone(override_text)
        self.assertEqual(template, schema)

    def test_load_schema_applies_override_props(self):
        schema = {"flag": {"type": "checkbox", "default": True}}
        override = {"flag": {"override-props": True, "default": False}}
        uuid, _, _schema_text, override_text = self.write_applet_schema(schema, override=override)

        _, _, loaded_override, template = cc.load_applet_schema(uuid)

        self.assertEqual(loaded_override, override_text)
        self.assertEqual(template["flag"], {"type": "checkbox", "default": False})

    def test_load_schema_override_replacement(self):
        schema = {"flag": {"type": "checkbox", "default": True}}
        override = {"flag": {"default": False}, "scalar": 42}
        uuid, _, _, _ = self.write_applet_schema(schema, override=override)

        _, _, _, template = cc.load_applet_schema(uuid)

        self.assertEqual(template["flag"], {"default": False})
        self.assertEqual(template["scalar"], 42)

    def test_load_schema_override_props_requires_base(self):
        schema = {"flag": {"type": "checkbox", "default": True}}
        override = {"missing": {"override-props": True, "default": False}}
        uuid, _, _, _ = self.write_applet_schema(schema, override=override)

        self.assert_config_error(
            1,
            "applet settings override for 'missing' has no base setting",
            cc.load_applet_schema,
            uuid,
        )

    def test_load_schema_errors(self):
        uuid, applet_dir, _, _ = self.write_applet_schema({"flag": {"default": True}})

        (applet_dir / "settings-schema.json").write_text("{not json", encoding="utf-8")
        self.assert_config_error(
            1,
            "cannot parse applet settings schema",
            cc.load_applet_schema,
            uuid,
        )

        (applet_dir / "settings-schema.json").write_text("[]", encoding="utf-8")
        self.assert_config_error(
            1,
            "applet settings schema",
            cc.load_applet_schema,
            uuid,
        )

        (applet_dir / "settings-schema.json").write_text("{}", encoding="utf-8")
        (applet_dir / "settings-override.json").write_text("{not json", encoding="utf-8")
        self.assert_config_error(
            1,
            "cannot parse applet settings override",
            cc.load_applet_schema,
            uuid,
        )

        (applet_dir / "settings-override.json").write_text("[]", encoding="utf-8")
        self.assert_config_error(
            1,
            "applet settings override",
            cc.load_applet_schema,
            uuid,
        )

        (applet_dir / "settings-schema.json").unlink()
        self.assert_config_error(
            1,
            "cannot read applet settings schema",
            cc.load_applet_schema,
            uuid,
        )


class AppletConfigTests(BaseTestCase):
    def test_default_value_respects_override(self):
        schema = {
            "flag": {"type": "checkbox", "default": True},
            "other": {"type": "spinbutton", "default": 3},
        }
        override = {"other": {"override-props": True, "default": 5}}
        uuid, _, _, _ = self.write_applet_schema(schema, override=override)

        self.assertIs(cc.get_applet_default_value(uuid, "flag"), True)
        self.assertEqual(cc.get_applet_default_value(uuid, "other"), 5)

    def test_default_value_errors(self):
        uuid, _, _, _ = self.write_applet_schema({"nodefault": {"type": "checkbox"}, "scalar": 1})

        self.assert_config_error(
            1, "no default for 'missing'", cc.get_applet_default_value, uuid, "missing"
        )
        self.assert_config_error(
            1, "no default for 'nodefault'", cc.get_applet_default_value, uuid, "nodefault"
        )
        self.assert_config_error(
            1, "no default for 'scalar'", cc.get_applet_default_value, uuid, "scalar"
        )

    def test_write_creates_file_with_defaults_checksum_and_mode(self):
        schema = {
            "flag": {"type": "checkbox", "default": True},
            "other": {"type": "spinbutton", "default": 3},
        }
        override = {"other": {"override-props": True, "default": 5}}
        uuid, _, schema_text, override_text = self.write_applet_schema(schema, override=override)

        cc.write_applet_setting(uuid, "1", "flag", False)

        path = cc.SPICES_DIR / uuid / "1.json"
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        assert override_text is not None
        expected_md5 = (
            hashlib.md5(schema_text.encode("utf-8")).hexdigest()
            + hashlib.md5(override_text.encode("utf-8")).hexdigest()
        )
        self.assertEqual(data["__md5__"], expected_md5)
        self.assertIs(data["flag"]["value"], False)
        self.assertEqual(data["other"]["value"], 5)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.assertIn('\n    "flag": {', text)
        self.assertFalse(text.endswith("\n"))
        self.assertEqual(list(path.parent.glob(".tmp-*")), [])

    def test_write_creates_file_without_override_checksum(self):
        schema = {"flag": {"type": "checkbox", "default": True}}
        uuid, _, schema_text, _ = self.write_applet_schema(schema)

        cc.write_applet_setting(uuid, "1", "flag", False)

        data = json.loads((cc.SPICES_DIR / uuid / "1.json").read_text(encoding="utf-8"))
        self.assertEqual(data["__md5__"], hashlib.md5(schema_text.encode("utf-8")).hexdigest())

    def test_write_updates_existing_file_and_preserves_mode(self):
        schema = {
            "flag": {"type": "checkbox", "default": True},
            "other": {"type": "spinbutton", "default": 3},
        }
        uuid, _, _, _ = self.write_applet_schema(schema)
        path = cc.SPICES_DIR / uuid / "1.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"flag": {"value": True}, "custom": 1, "__md5__": "old"},
                indent=4,
            ),
            encoding="utf-8",
        )
        os.chmod(path, 0o600)

        cc.write_applet_setting(uuid, "1", "flag", False)

        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertIs(data["flag"]["value"], False)
        self.assertEqual(data["custom"], 1)
        self.assertEqual(data["__md5__"], "old")
        self.assertNotIn("other", data)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_write_adds_missing_template_key_to_existing_file(self):
        uuid, _, _, _ = self.write_applet_schema({"other": {"type": "spinbutton", "default": 3}})
        path = cc.SPICES_DIR / uuid / "1.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"flag": {"value": True}}), encoding="utf-8")

        cc.write_applet_setting(uuid, "1", "other", 9)

        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["flag"]["value"], True)
        self.assertEqual(data["other"]["value"], 9)

    def test_write_validation_errors(self):
        uuid, applet_dir, _, _ = self.write_applet_schema({"flag": {"default": True}, "scalar": 1})
        cc.write_applet_setting(uuid, "1", "flag", False)

        self.assert_config_error(
            1,
            "setting 'missing' not found in",
            cc.write_applet_setting,
            uuid,
            "1",
            "missing",
            False,
        )
        self.assert_config_error(
            1,
            "setting 'scalar' in",
            cc.write_applet_setting,
            uuid,
            "1",
            "scalar",
            False,
        )

        path = cc.SPICES_DIR / uuid / "1.json"
        path.write_text("{broken", encoding="utf-8")
        self.assert_config_error(
            1,
            "cannot parse applet settings file",
            cc.write_applet_setting,
            uuid,
            "1",
            "flag",
            False,
        )
        self.assertIn(
            "fix or remove it, then retry",
            str(self._last_error(lambda: cc.write_applet_setting(uuid, "1", "flag", False))),
        )

        path.write_text("[]", encoding="utf-8")
        self.assert_config_error(
            1,
            "applet settings file",
            cc.write_applet_setting,
            uuid,
            "1",
            "flag",
            False,
        )

        path.write_text(json.dumps({"flag": True}), encoding="utf-8")
        self.assert_config_error(
            1,
            "setting 'flag' in",
            cc.write_applet_setting,
            uuid,
            "1",
            "flag",
            False,
        )

        (applet_dir / "settings-schema.json").unlink()
        self.assert_config_error(
            1,
            "cannot read applet settings schema",
            cc.write_applet_setting,
            uuid,
            "2",
            "flag",
            False,
        )

    def _last_error(self, func):
        with self.assertRaises(cc.ConfigError) as ctx:
            func()
        return ctx.exception


class GSettingsTests(BaseTestCase):
    def test_get_applet_instances_parses_entries(self):
        output = (
            "@as ['panel1:left:3:grouped-window-list@cinnamon.org:2', "
            "'panel1:right:1:other@example.com:5', "
            "'panel2:top:0:grouped-window-list@cinnamon.org:7']\n"
        )
        with patch.object(
            cc.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout=output, stderr=""),
        ) as run:
            instances = cc.get_applet_instances("grouped-window-list@cinnamon.org")

        self.assertEqual(instances, ["2", "7"])
        run.assert_called_once_with(
            ["gsettings", "get", cc.CINNAMON_SCHEMA, "enabled-applets"],
            capture_output=True,
            text=True,
            check=True,
        )

    def test_get_applet_instances_without_as_prefix(self):
        output = "['panel1:left:3:uuid@example.com:4']\n"
        with patch.object(
            cc.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout=output, stderr=""),
        ):
            self.assertEqual(cc.get_applet_instances("uuid@example.com"), ["4"])

    def test_get_applet_instances_parse_errors_exit_2(self):
        with patch.object(
            cc.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="not a list\n", stderr=""),
        ):
            self.assert_config_error(
                2,
                "could not parse enabled-applets list",
                cc.get_applet_instances,
                "uuid@example.com",
            )

        for output in ("@as [1]\n", "@as 'string'\n", "42\n"):
            with patch.object(
                cc.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=0, stdout=output, stderr=""),
            ):
                self.assert_config_error(
                    2,
                    "enabled-applets list is not a list of strings",
                    cc.get_applet_instances,
                    "uuid@example.com",
                )

    def test_get_applet_instances_with_config_merges_enabled_and_saved(self):
        uuid = "test@example.com"
        applet_dir = cc.SPICES_DIR / uuid
        applet_dir.mkdir(parents=True)
        (applet_dir / "2.json").write_text("{}", encoding="utf-8")
        (applet_dir / ".hidden.json").write_text("{}", encoding="utf-8")
        (applet_dir / "note.txt").write_text("{}", encoding="utf-8")
        (applet_dir / "dir.json").mkdir()

        with patch.object(cc, "get_applet_instances", return_value=["1", "1", "3"]):
            self.assertEqual(cc.get_applet_instances_with_config(uuid), ["1", "2", "3"])

    def test_get_applet_instances_with_config_without_directory(self):
        with patch.object(cc, "get_applet_instances", return_value=["2", "1"]):
            self.assertEqual(cc.get_applet_instances_with_config("missing@example.com"), ["1", "2"])

    def test_set_keybinding_formats_gvariant(self):
        with patch.object(cc.subprocess, "run") as run:
            cc.set_keybinding("schema", "key", ["<Super>1", "<Super>2"])
        run.assert_called_once_with(
            ["gsettings", "set", "schema", "key", '["<Super>1", "<Super>2"]'],
            check=True,
        )

        with patch.object(cc.subprocess, "run") as run:
            cc.set_keybinding("schema", "key", [])
        run.assert_called_once_with(["gsettings", "set", "schema", "key", "@as []"], check=True)

        with patch.object(cc.subprocess, "run") as run:
            cc.set_keybinding("schema", "key", ["é"])
        run.assert_called_once_with(["gsettings", "set", "schema", "key", '["é"]'], check=True)

    def test_reset_gsettings_key(self):
        results = [
            SimpleNamespace(returncode=0, stdout="", stderr=""),
            SimpleNamespace(returncode=0, stdout="@as []\n", stderr=""),
        ]
        out = io.StringIO()
        with (
            patch.object(cc.subprocess, "run", side_effect=results) as run,
            contextlib.redirect_stdout(out),
        ):
            cc.reset_gsettings_key("schema", "key")

        self.assertEqual(
            run.call_args_list,
            [
                call(["gsettings", "reset", "schema", "key"], check=True),
                call(
                    ["gsettings", "get", "schema", "key"],
                    capture_output=True,
                    text=True,
                    check=True,
                ),
            ],
        )
        self.assertEqual(out.getvalue(), "  key = @as [] (Cinnamon default)\n")

    def test_require_commands(self):
        with patch.object(cc.shutil, "which", return_value="/usr/bin/tool"):
            cc.require_commands("tool")

        with patch.object(cc.shutil, "which", side_effect=["/bin/gsettings", None]):
            self.assert_config_error(
                1, "required command not found: gdbus", cc.require_commands, "gsettings", "gdbus"
            )

    def test_require_schema_matches_full_lines(self):
        with patch.object(
            cc.subprocess,
            "run",
            return_value=SimpleNamespace(
                returncode=0,
                stdout="org.cinnamon\norg.cinnamon.desktop.wm.preferences\n",
                stderr="",
            ),
        ) as run:
            cc.require_schema("org.cinnamon")

        run.assert_called_once_with(
            ["gsettings", "list-schemas"], capture_output=True, text=True, check=True
        )

        with patch.object(
            cc.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="org.cinnamon\n", stderr=""),
        ):
            self.assert_config_error(
                1,
                "GSettings schema not found: org.cinnamon.desktop",
                cc.require_schema,
                "org.cinnamon.desktop",
            )


class LiveNotificationTests(BaseTestCase):
    UUID = "grouped-window-list@cinnamon.org"

    def test_notify_success(self):
        results = [
            SimpleNamespace(returncode=0, stdout="(true,)\n", stderr=""),
            SimpleNamespace(returncode=0, stdout="", stderr=""),
        ]
        with patch.object(cc.subprocess, "run", side_effect=results) as run:
            result = cc.notify_applet_setting(self.UUID, "2", "flag", "false")

        self.assertTrue(result)
        owner_call, update_call = run.call_args_list
        self.assertEqual(
            owner_call.args[0],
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
                cc.CINNAMON_BUS_NAME,
            ],
        )
        self.assertEqual(owner_call.kwargs, {"capture_output": True, "check": False, "text": True})
        self.assertEqual(
            update_call.args[0],
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                cc.CINNAMON_BUS_NAME,
                "--object-path",
                cc.CINNAMON_OBJECT_PATH,
                "--method",
                "org.Cinnamon.updateSetting",
                self.UUID,
                "2",
                "flag",
                "false",
            ],
        )
        self.assertEqual(update_call.kwargs, {"check": False, "stdout": subprocess.DEVNULL})

    def test_notify_no_owner(self):
        with patch.object(
            cc.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="(false,)\n", stderr=""),
        ) as run:
            self.assertFalse(cc.notify_applet_setting(self.UUID, "2", "flag", "false"))
        self.assertEqual(run.call_count, 1)

    def test_notify_failures(self):
        owner_ok = SimpleNamespace(returncode=0, stdout="(true,)\n", stderr="")

        with patch.object(
            cc.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=1, stdout="(true,)\n", stderr=""),
        ):
            self.assertFalse(cc.notify_applet_setting(self.UUID, "2", "flag", "false"))

        with patch.object(
            cc.subprocess,
            "run",
            side_effect=[owner_ok, SimpleNamespace(returncode=1, stdout="", stderr="")],
        ):
            self.assertFalse(cc.notify_applet_setting(self.UUID, "2", "flag", "false"))

        with patch.object(cc.subprocess, "run", side_effect=OSError("no gdbus")):
            self.assertFalse(cc.notify_applet_setting(self.UUID, "2", "flag", "false"))

        with patch.object(cc.subprocess, "run", side_effect=[owner_ok, OSError("failed")]):
            self.assertFalse(cc.notify_applet_setting(self.UUID, "2", "flag", "false"))


class AppletOperationTests(BaseTestCase):
    UUID = "grouped-window-list@cinnamon.org"

    def test_update_notifies_before_writing(self):
        events = []
        out = io.StringIO()

        def notify(*args):
            events.append(("notify", args))
            return True

        def write(*args):
            events.append(("write", args))

        with (
            patch.object(cc, "notify_applet_setting", side_effect=notify),
            patch.object(cc, "write_applet_setting", side_effect=write),
            contextlib.redirect_stdout(out),
        ):
            cc.update_applet_instance(self.UUID, "2", "flag", False)

        self.assertEqual(
            events,
            [
                ("notify", (self.UUID, "2", "flag", "false")),
                ("write", (self.UUID, "2", "flag", False)),
            ],
        )
        self.assertIn(f"{self.UUID} (instance 2): flag = false (applied live)", out.getvalue())

    def test_update_when_notify_fails_or_disabled(self):
        out = io.StringIO()
        with (
            patch.object(cc, "notify_applet_setting", return_value=False),
            patch.object(cc, "write_applet_setting") as write,
            contextlib.redirect_stdout(out),
        ):
            cc.update_applet_instance(self.UUID, "2", "flag", True)
        write.assert_called_once_with(self.UUID, "2", "flag", True)
        self.assertIn("(saved; takes effect on next login)", out.getvalue())

        out = io.StringIO()
        with (
            patch.object(cc, "notify_applet_setting") as notify,
            patch.object(cc, "write_applet_setting") as write,
            contextlib.redirect_stdout(out),
        ):
            cc.update_applet_instance(self.UUID, "2", "flag", True, notify=False)
        notify.assert_not_called()
        write.assert_called_once_with(self.UUID, "2", "flag", True)
        self.assertIn("(saved; applet not enabled, takes effect when loaded)", out.getvalue())

    def test_set_applet_setting_all_instances(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.object(cc, "get_applet_instances", return_value=[]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            cc.set_applet_setting_all_instances(self.UUID, "flag", False)
        self.assertEqual(
            err.getvalue(),
            f"warning: applet {self.UUID} is not enabled in this session; skipping\n",
        )

        with (
            patch.object(cc, "get_applet_instances", return_value=["1", "2"]),
            patch.object(cc, "update_applet_instance") as update,
        ):
            cc.set_applet_setting_all_instances(self.UUID, "flag", False)
        self.assertEqual(
            update.call_args_list,
            [call(self.UUID, "1", "flag", False), call(self.UUID, "2", "flag", False)],
        )

    def test_reset_applet_setting_all_instances(self):
        with (
            patch.object(cc, "get_applet_default_value", return_value=True),
            patch.object(cc, "get_applet_instances", return_value=["1"]),
            patch.object(cc, "get_applet_instances_with_config", return_value=["1", "2"]),
            patch.object(cc, "update_applet_instance") as update,
        ):
            cc.reset_applet_setting_all_instances(self.UUID, "flag")

        self.assertEqual(
            [(c.args[1], c.args[4]) for c in update.call_args_list],
            [("1", True), ("2", False)],
        )

    def test_reset_applet_setting_no_saved_settings(self):
        out = io.StringIO()
        with (
            patch.object(cc, "get_applet_default_value", return_value=True),
            patch.object(cc, "get_applet_instances", return_value=[]),
            patch.object(cc, "get_applet_instances_with_config", return_value=[]),
            patch.object(cc, "update_applet_instance") as update,
            contextlib.redirect_stdout(out),
        ):
            cc.reset_applet_setting_all_instances(self.UUID, "flag")

        update.assert_not_called()
        self.assertEqual(out.getvalue(), f"  {self.UUID}: no saved settings to reset\n")


class CliTests(BaseTestCase):
    def test_usage_and_help(self):
        out = io.StringIO()
        with (
            patch.object(sys, "argv", ["configure-cinnamon.py", "--help"]),
            patch.object(cc, "require_commands") as require_commands,
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(cc.run(["--help"]), 0)
        require_commands.assert_not_called()
        self.assertIn("Usage: configure-cinnamon.py [--reset]", out.getvalue())
        self.assertIn("--reset", out.getvalue())

    def test_argument_errors(self):
        self.assert_config_error(
            1, "too many arguments (try --help)", cc.run, ["--reset", "--help"]
        )
        self.assert_config_error(1, "unknown option: --bogus (try --help)", cc.run, ["--bogus"])

    def test_apply_mode(self):
        with (
            patch.object(cc, "require_commands") as require_commands,
            patch.object(cc, "require_schema") as require_schema,
            patch.object(cc, "apply_all") as apply_all,
            patch.object(cc, "reset_all") as reset_all,
        ):
            self.assertEqual(cc.run([]), 0)

        require_commands.assert_called_once_with("gsettings", "gdbus")
        self.assertEqual(
            require_schema.call_args_list,
            [
                call(cc.CINNAMON_SCHEMA),
                call(cc.WM_PREFS_SCHEMA),
                call(cc.WM_KEYBINDINGS_SCHEMA),
            ],
        )
        apply_all.assert_called_once_with()
        reset_all.assert_not_called()

    def test_reset_mode(self):
        with (
            patch.object(cc, "require_commands"),
            patch.object(cc, "require_schema"),
            patch.object(cc, "apply_all") as apply_all,
            patch.object(cc, "reset_all") as reset_all,
        ):
            self.assertEqual(cc.run(["--reset"]), 0)

        reset_all.assert_called_once_with()
        apply_all.assert_not_called()

    def test_main_error_handling(self):
        with patch.object(cc, "run", return_value=0):
            self.assertEqual(cc.main(), 0)

        err = io.StringIO()
        with (
            patch.object(cc, "run", side_effect=cc.ConfigError("bad", 2)),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(cc.main(), 2)
        self.assertEqual(err.getvalue(), "error: bad\n")

        with patch.object(cc, "run", side_effect=subprocess.CalledProcessError(5, ["cmd"])):
            self.assertEqual(cc.main(), 5)
        with patch.object(cc, "run", side_effect=subprocess.CalledProcessError(0, ["cmd"])):
            self.assertEqual(cc.main(), 1)

        err = io.StringIO()
        with (
            patch.object(cc, "run", side_effect=OSError("disk error")),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(cc.main(), 1)
        self.assertEqual(err.getvalue(), "error: disk error\n")


if __name__ == "__main__":
    unittest.main()
