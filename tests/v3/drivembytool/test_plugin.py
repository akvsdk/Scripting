import importlib.util
import sys
import types
import unittest
from pathlib import Path


PLUGIN_PATH = (
    Path(__file__).resolve().parents[3]
    / "plugins.v3"
    / "drivembytool"
    / "__init__.py"
)


class _DummyEvent:
    def __init__(self, event_data=None):
        self.event_data = event_data or {}


class _DummyEventManager:
    @staticmethod
    def register(_event_type):
        def _decorator(func):
            return func

        return _decorator


class _DummyLogger:
    def info(self, *_args, **_kwargs):
        pass

    def warning(self, *_args, **_kwargs):
        pass

    def error(self, *_args, **_kwargs):
        pass

    def debug(self, *_args, **_kwargs):
        pass


class _DummyPluginBase:
    def __init__(self):
        self._store = {}
        self.posted_messages = []
        self.updated_configs = []

    def get_data(self, key):
        return self._store.get(key)

    def save_data(self, key, value):
        self._store[key] = value

    def update_config(self, config):
        self.updated_configs.append(dict(config))
        return True

    def post_message(self, **kwargs):
        self.posted_messages.append(kwargs)


class _DummyResponse:
    def __init__(self, status_code=200, text="ok"):
        self.status_code = status_code
        self.text = text


def _load_plugin_module():
    """在无 MoviePilot 宿主环境下注入最小 V3 SDK 桩并加载插件模块。"""
    scheduler_calls = {"added": [], "removed": []}
    http_calls = []

    class _DummyRequestUtils:
        def __init__(self, headers=None, timeout=15):
            self.headers = headers or {}
            self.timeout = timeout

        def post_res(self, url, json=None):
            http_calls.append({"url": url, "json": json, "headers": self.headers})
            return _DummyResponse(status_code=200, text='{"ok":true}')

    def _add_once_job(plugin_id, job_id, func, job_name, delay_seconds=0):
        scheduler_calls["added"].append(
            {
                "plugin_id": plugin_id,
                "job_id": job_id,
                "func": func,
                "job_name": job_name,
                "delay_seconds": delay_seconds,
            }
        )
        return True

    def _remove_once_job(plugin_id, job_id):
        scheduler_calls["removed"].append((plugin_id, job_id))
        return True

    # Build fake app.* module tree
    app_mod = types.ModuleType("app")
    schemas_mod = types.ModuleType("app.schemas")
    types_mod = types.ModuleType("app.schemas.types")
    types_mod.EventType = types.SimpleNamespace(
        TransferComplete="transfer.complete",
        PluginAction="plugin.action",
    )
    types_mod.NotificationType = types.SimpleNamespace(
        MediaServer="MediaServer",
        Manual="Manual",
    )

    sdk_mod = types.ModuleType("app.sdk")
    sdk_plugin_mod = types.ModuleType("app.sdk.plugin")
    sdk_plugin_mod._PluginBase = _DummyPluginBase

    sdk_events_mod = types.ModuleType("app.sdk.events")
    sdk_events_mod.Event = _DummyEvent
    sdk_events_mod.eventmanager = _DummyEventManager()

    sdk_logging_mod = types.ModuleType("app.sdk.logging")
    sdk_logging_mod.logger = _DummyLogger()

    sdk_network_mod = types.ModuleType("app.sdk.network")
    sdk_network_mod.RequestUtils = _DummyRequestUtils

    sdk_scheduler_mod = types.ModuleType("app.sdk.scheduler")
    sdk_scheduler_mod.add_plugin_once_job = _add_once_job
    sdk_scheduler_mod.remove_plugin_once_job = _remove_once_job
    sdk_mod.scheduler = sdk_scheduler_mod

    injected = {
        "app": app_mod,
        "app.schemas": schemas_mod,
        "app.schemas.types": types_mod,
        "app.sdk": sdk_mod,
        "app.sdk.plugin": sdk_plugin_mod,
        "app.sdk.events": sdk_events_mod,
        "app.sdk.logging": sdk_logging_mod,
        "app.sdk.network": sdk_network_mod,
        "app.sdk.scheduler": sdk_scheduler_mod,
    }
    sys.modules.update(injected)

    spec = importlib.util.spec_from_file_location("drivembytool_plugin", PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module, scheduler_calls, http_calls


class TestDrivembyTool(unittest.TestCase):
    def setUp(self):
        self.mod, self.scheduler_calls, self.http_calls = _load_plugin_module()
        self.plugin = self.mod.DrivembyTool()

    def test_form_and_api_contract(self):
        form, model = self.plugin.get_form()
        self.assertIsInstance(form, list)
        self.assertEqual(model["delay_seconds"], 10)
        self.assertEqual(model["drive"], "pan115")

        apis = self.plugin.get_api()
        self.assertEqual(len(apis), 1)
        self.assertEqual(apis[0]["path"], "/webhook")
        self.assertEqual(apis[0]["auth"], "apikey")
        self.assertEqual(apis[0]["methods"], ["POST"])

    def test_transfer_complete_delayed_debounce_and_mapping(self):
        self.plugin.init_plugin(
            {
                "enabled": True,
                "refresh_enabled": True,
                "refresh_token": "tok_test_123",
                "drive": "pan115",
                "delay_seconds": 15,
                "path_prefix_filter": "/CloudNAS/115/影视",
                "path_mapping": "/CloudNAS/115/影视:/影视",
            }
        )
        transferinfo = types.SimpleNamespace(
            target_diritem=types.SimpleNamespace(
                path="/CloudNAS/115/影视/剧集/测试剧 (2026)/Season 01"
            )
        )
        self.plugin.handle_transfer_complete(_DummyEvent({"transferinfo": transferinfo}))

        self.assertEqual(len(self.scheduler_calls["added"]), 1)
        job = self.scheduler_calls["added"][0]
        self.assertEqual(job["plugin_id"], "DrivembyTool")
        self.assertEqual(job["delay_seconds"], 15)
        self.assertEqual(len(self.http_calls), 0)

        # Execute scheduled callback
        job["func"]()
        self.assertEqual(len(self.http_calls), 1)
        req = self.http_calls[0]
        self.assertEqual(req["url"], "https://drivemby.com/api/hooks/refresh")
        self.assertEqual(req["headers"]["Authorization"], "Bearer tok_test_123")
        self.assertEqual(
            req["json"],
            {"path": "/影视/剧集/测试剧 (2026)/Season 01", "drive": "pan115"},
        )

    def test_transfer_complete_zero_delay_runs_immediately(self):
        self.plugin.init_plugin(
            {
                "enabled": True,
                "refresh_enabled": True,
                "refresh_token": "tok_zero",
                "drive": "",
                "delay_seconds": 0,
            }
        )
        self.plugin.handle_transfer_complete(
            _DummyEvent({"file_path": "/影视/电影/新片 (2026)/新片.mkv"})
        )
        self.assertEqual(len(self.scheduler_calls["added"]), 0)
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(self.http_calls[0]["json"], {"path": "/影视/电影/新片 (2026)"})

    def test_webhook_episode_notification_and_secret(self):
        self.plugin.init_plugin(
            {
                "enabled": True,
                "notify_enabled": True,
                "webhook_secret": "s3cr3t",
                "notify_userid": "u_001",
            }
        )
        payload = {
            "Event": "library.new",
            "Title": "新入库：剧名 S01E03",
            "Description": "《剧名》第 1 季第 3 集已加入片库",
            "Date": "2026-10-01T08:00:00.000Z",
            "Server": {"Name": "Drivemby"},
            "Item": {
                "Type": "Episode",
                "Name": "剧名",
                "SeriesName": "剧名",
                "ProviderIds": {"Tmdb": "12345"},
                "ParentIndexNumber": 1,
                "IndexNumber": 3,
            },
        }

        bad = self.plugin.receive_webhook(payload, secret="wrong")
        self.assertFalse(bad["success"])
        self.assertEqual(len(self.plugin.posted_messages), 0)

        ok = self.plugin.receive_webhook(payload, secret="s3cr3t")
        self.assertTrue(ok["success"])
        self.assertEqual(len(self.plugin.posted_messages), 1)
        msg = self.plugin.posted_messages[0]
        self.assertEqual(msg["title"], "新入库：剧名 S01E03")
        self.assertIn("《剧名》第 1 季第 3 集已加入片库", msg["text"])
        self.assertIn("来源：Drivemby · 新入库", msg["text"])
        self.assertNotIn("library.new", msg["text"])
        self.assertNotIn("T08:00:00", msg["text"])
        self.assertIn("https://www.themoviedb.org/tv/12345", msg["text"])
        self.assertEqual(msg["userid"], "u_001")

        # History page renders table
        page = self.plugin.get_page()
        self.assertEqual(page[0]["component"], "VCard")

    def test_stop_service_cleans_pending_jobs(self):
        self.plugin.init_plugin(
            {
                "enabled": True,
                "refresh_enabled": True,
                "refresh_token": "tok_abc",
                "delay_seconds": 30,
            }
        )
        self.plugin.handle_transfer_complete(_DummyEvent({"target_path": "/影视/新剧"}))
        self.assertEqual(len(self.scheduler_calls["added"]), 1)
        self.plugin.stop_service()
        self.assertEqual(len(self.scheduler_calls["removed"]), 1)


if __name__ == "__main__":
    unittest.main()
