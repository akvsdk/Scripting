from datetime import datetime, timezone
import hashlib
import posixpath
import threading
from typing import Any, Optional

from app.schemas.types import EventType, NotificationType
from app.sdk import scheduler as scheduler_sdk
from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from app.sdk.plugin import _PluginBase


_VIDEO_EXTENSIONS = {
    ".mkv",
    ".mp4",
    ".avi",
    ".mov",
    ".wmv",
    ".flv",
    ".ts",
    ".m2ts",
    ".iso",
    ".strm",
    ".webm",
    ".rmvb",
}
_MAX_HISTORY = 50


class DrivembyTool(_PluginBase):
    """MoviePilot V3 与 Drivemby 双向联动插件。"""

    plugin_name = "Drivemby 工具箱"
    plugin_desc = (
        "整理完成后延迟防抖触发 Drivemby 增量刷新，并接收 Drivemby 入库 Webhook "
        "转发到 MoviePilot 消息渠道。"
    )
    plugin_icon = "Moviepilot_A.png"
    plugin_version = "1.0.1"
    plugin_author = "akvsdk"
    author_url = "https://github.com/akvsdk/Scripting"
    plugin_config_prefix = "drivembytool_"
    plugin_order = 25
    auth_level = 1

    _enabled: bool = False
    _refresh_enabled: bool = True
    _notify_enabled: bool = True
    _drivemby_base_url: str = "https://drivemby.com"
    _refresh_token: str = ""
    _drive: str = "pan115"
    _delay_seconds: int = 10
    _path_prefix_filter: str = ""
    _path_mapping: str = ""
    _default_refresh_path: str = ""
    _webhook_secret: str = ""
    _notify_userid: str = ""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._pending_job_ids: set[str] = set()

    def init_plugin(self, config: dict | None = None) -> None:
        """读取插件配置并按需触发一次性测试刷新。"""
        config = config or {}
        self.stop_service()

        self._enabled = bool(config.get("enabled", False))
        self._refresh_enabled = bool(config.get("refresh_enabled", True))
        self._notify_enabled = bool(config.get("notify_enabled", True))
        self._drivemby_base_url = (
            str(config.get("drivemby_base_url") or "https://drivemby.com")
            .strip()
            .rstrip("/")
        )
        self._refresh_token = str(config.get("refresh_token") or "").strip()
        self._drive = str(config.get("drive") or "").strip()
        self._delay_seconds = self._parse_non_negative_int(
            config.get("delay_seconds"), default=10
        )
        self._path_prefix_filter = str(config.get("path_prefix_filter") or "").strip()
        self._path_mapping = str(config.get("path_mapping") or "").strip()
        self._default_refresh_path = str(
            config.get("default_refresh_path") or ""
        ).strip()
        self._webhook_secret = str(config.get("webhook_secret") or "").strip()
        self._notify_userid = str(config.get("notify_userid") or "").strip()

        if config.get("onlyonce"):
            updated = dict(config)
            updated["onlyonce"] = False
            self.update_config(updated)
            if self._enabled:
                self._schedule_once_job(
                    job_id="manual_once_refresh",
                    job_name=f"{self.plugin_name} 立即刷新一次",
                    func=self._run_default_refresh,
                    delay_seconds=3,
                )

    def get_state(self) -> bool:
        """返回插件启用状态。"""
        return self._enabled

    @staticmethod
    def get_command() -> list[dict[str, Any]]:
        """注册远程手动刷新命令。"""
        return [
            {
                "cmd": "/drivemby_refresh",
                "event": EventType.PluginAction,
                "desc": "手动触发 Drivemby 增量刷新",
                "category": "媒体库",
                "data": {"action": "drivemby_refresh"},
            }
        ]

    def get_api(self) -> list[dict[str, Any]]:
        """注册接收 Drivemby 入库 Webhook 的接口。"""
        return [
            {
                "path": "/webhook",
                "endpoint": self.receive_webhook,
                "methods": ["POST"],
                "auth": "apikey",
                "summary": "接收 Drivemby 入库 Webhook 并推送到 MP 消息渠道",
            }
        ]

    def get_form(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """返回 Vuetify 配置表单与默认配置。"""
        plugin_id = self.__class__.__name__
        webhook_hint = (
            f"Drivemby 入库 Webhook 地址："
            f"https://<你的MP域名>/api/v1/plugin/{plugin_id}/webhook?apikey=<你的MP_API_TOKEN>"
            f"（若填写了下方 Webhook Secret，请在末尾追加 &secret=<你的Secret>）"
        )
        return [
            {
                "component": "VForm",
                "content": [
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VAlert",
                                        "props": {
                                            "type": "info",
                                            "variant": "tonal",
                                            "text": webhook_hint,
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "enabled",
                                            "label": "启用插件",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "refresh_enabled",
                                            "label": "整理后自动刷新",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "notify_enabled",
                                            "label": "入库 Webhook 推送",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "onlyonce",
                                            "label": "保存后立即刷新一次",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "refresh_token",
                                            "label": "Drivemby API 令牌",
                                            "placeholder": "控制台「API 令牌与刷新通知」创建的令牌",
                                            "type": "password",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "drivemby_base_url",
                                            "label": "Drivemby 服务地址",
                                            "placeholder": "https://drivemby.com",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "drive",
                                            "label": "网盘标识 (drive)",
                                            "placeholder": "例如 pan115、baidu，单网盘可留空",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "delay_seconds",
                                            "label": "延迟刷新时间（秒）",
                                            "placeholder": "10（0 为立即刷新，同目录自动防抖合并）",
                                            "type": "number",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "default_refresh_path",
                                            "label": "默认刷新目录",
                                            "placeholder": "例如 /影视（供立即刷新与远程命令使用）",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "webhook_secret",
                                            "label": "Webhook Secret（可选）",
                                            "placeholder": "留空则仅依赖 MP apikey 鉴权",
                                            "type": "password",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "notify_userid",
                                            "label": "指定推送用户 ID（可选）",
                                            "placeholder": "留空则按 MP 默认通知配置群发",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextarea",
                                        "props": {
                                            "model": "path_prefix_filter",
                                            "label": "仅刷新以下前缀路径（可选，每行一条）",
                                            "rows": 3,
                                            "placeholder": "/CloudNAS/115/影视\n/影视",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextarea",
                                        "props": {
                                            "model": "path_mapping",
                                            "label": "路径前缀映射（可选，每行 原前缀:目标前缀）",
                                            "rows": 3,
                                            "placeholder": "/CloudNAS/115/影视:/影视",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                ],
            }
        ], {
            "enabled": False,
            "refresh_enabled": True,
            "notify_enabled": True,
            "onlyonce": False,
            "refresh_token": "",
            "drivemby_base_url": "https://drivemby.com",
            "drive": "pan115",
            "delay_seconds": 10,
            "default_refresh_path": "",
            "webhook_secret": "",
            "notify_userid": "",
            "path_prefix_filter": "",
            "path_mapping": "",
        }

    def get_page(self) -> list[dict[str, Any]]:
        """返回最近刷新与入库推送记录页面。"""
        history: list[dict[str, Any]] = self.get_data("history") or []
        if not history:
            return [
                {
                    "component": "VAlert",
                    "props": {
                        "type": "info",
                        "variant": "tonal",
                        "text": "暂无联动记录。整理媒体或收到 Drivemby 入库 Webhook 后将在此展示。",
                    },
                }
            ]

        rows = [
            {
                "component": "tr",
                "content": [
                    {"component": "td", "text": item.get("time", "")},
                    {"component": "td", "text": item.get("action", "")},
                    {"component": "td", "text": item.get("target", "")},
                    {"component": "td", "text": item.get("status", "")},
                    {"component": "td", "text": item.get("detail", "")},
                ],
            }
            for item in history
        ]

        return [
            {
                "component": "VCard",
                "props": {"variant": "tonal"},
                "content": [
                    {
                        "component": "VTable",
                        "props": {"hover": True},
                        "content": [
                            {
                                "component": "thead",
                                "content": [
                                    {
                                        "component": "tr",
                                        "content": [
                                            {"component": "th", "text": "时间"},
                                            {"component": "th", "text": "类型"},
                                            {"component": "th", "text": "目标 / 片名"},
                                            {"component": "th", "text": "状态"},
                                            {"component": "th", "text": "详情"},
                                        ],
                                    }
                                ],
                            },
                            {"component": "tbody", "content": rows},
                        ],
                    }
                ],
            }
        ]

    def stop_service(self) -> None:
        """停止插件时清理尚未执行的延迟刷新任务。"""
        remove_fn = getattr(scheduler_sdk, "remove_plugin_once_job", None)
        with self._lock:
            pending = list(self._pending_job_ids)
            self._pending_job_ids.clear()
        if callable(remove_fn):
            plugin_id = self.__class__.__name__
            for job_id in pending:
                try:
                    remove_fn(plugin_id, job_id)
                except Exception as err:
                    logger.debug(f"[{plugin_id}] 清理延迟任务 {job_id} 失败: {err}")

    @eventmanager.register(EventType.TransferComplete)
    def handle_transfer_complete(self, event: Event) -> None:
        """监听 MoviePilot 整理完成事件，延迟防抖触发 Drivemby 增量刷新。"""
        if not self._enabled or not self._refresh_enabled or not event:
            return
        if not self._refresh_token:
            logger.warning(
                f"[{self.__class__.__name__}] 未配置 Drivemby API 令牌，跳过自动刷新。"
            )
            return

        raw_path = self._extract_target_path(event.event_data or {})
        if not raw_path:
            logger.debug(
                f"[{self.__class__.__name__}] 未能从整理事件中提取目标路径，跳过。"
            )
            return

        if not self._match_prefix_filter(raw_path):
            logger.debug(
                f"[{self.__class__.__name__}] 路径 {raw_path} 未命中前缀过滤，跳过。"
            )
            return

        mapped_path = self._apply_path_mapping(raw_path)
        self._dispatch_refresh(mapped_path, source="自动整理")

    @eventmanager.register(EventType.PluginAction)
    def handle_plugin_action(self, event: Event) -> None:
        """处理 /drivemby_refresh 远程命令。"""
        if not self._enabled or not event:
            return
        event_data = event.event_data or {}
        if event_data.get("action") != "drivemby_refresh":
            return

        arg_str = str(event_data.get("arg_str") or "").strip()
        target_path = arg_str or self._default_refresh_path
        userid = event_data.get("user") or self._notify_userid or None
        channel = event_data.get("channel")

        if not target_path:
            self.post_message(
                channel=channel,
                mtype=NotificationType.Manual,
                title="Drivemby 刷新失败",
                text="请先在插件配置中填写「默认刷新目录」，或使用 /drivemby_refresh <路径>。",
                userid=userid,
            )
            return

        ok, detail = self._trigger_drivemby_refresh(target_path, source="远程命令")
        self.post_message(
            channel=channel,
            mtype=NotificationType.Manual,
            title="Drivemby 增量刷新已触发" if ok else "Drivemby 增量刷新失败",
            text=f"目录：{target_path}\n结果：{detail}",
            userid=userid,
        )

    def receive_webhook(
        self,
        payload: dict[str, Any],
        secret: Optional[str] = None,
    ) -> dict[str, Any]:
        """接收 Drivemby 入库 Webhook 并通过 MoviePilot 消息渠道推送。"""
        if not self._enabled or not self._notify_enabled:
            return {"success": False, "message": "DrivembyTool 入库推送未启用"}

        if self._webhook_secret and secret != self._webhook_secret:
            logger.warning(f"[{self.__class__.__name__}] 收到无效 Webhook Secret。")
            return {"success": False, "message": "Invalid webhook secret"}

        if not isinstance(payload, dict) or not payload:
            return {"success": False, "message": "Empty payload"}

        title, text, target_label = self._format_webhook_message(payload)
        self.post_message(
            mtype=NotificationType.MediaServer,
            title=title,
            text=text,
            userid=self._notify_userid or None,
        )
        self._append_history(
            action="入库通知",
            target=target_label,
            status="成功",
            detail=title,
        )
        return {"success": True, "message": "ok"}

    def _run_default_refresh(self) -> None:
        if not self._default_refresh_path:
            self._append_history(
                action="立即刷新",
                target="(未配置默认目录)",
                status="跳过",
                detail="请在插件配置中填写「默认刷新目录」",
            )
            return
        self._trigger_drivemby_refresh(self._default_refresh_path, source="立即刷新")

    def _dispatch_refresh(self, target_path: str, source: str) -> None:
        """按配置的延迟时间安排防抖刷新；延迟为 0 时直接执行。"""
        if self._delay_seconds <= 0:
            self._trigger_drivemby_refresh(target_path, source=source)
            return

        digest = hashlib.sha1(target_path.encode("utf-8")).hexdigest()[:12]
        job_id = f"refresh_{digest}"
        scheduled = self._schedule_once_job(
            job_id=job_id,
            job_name=f"{self.plugin_name} 刷新 {target_path}",
            func=lambda p=target_path, s=source, jid=job_id: self._run_scheduled_refresh(
                p, s, jid
            ),
            delay_seconds=self._delay_seconds,
        )
        if not scheduled:
            self._trigger_drivemby_refresh(target_path, source=source)

    def _run_scheduled_refresh(self, target_path: str, source: str, job_id: str) -> None:
        with self._lock:
            self._pending_job_ids.discard(job_id)
        self._trigger_drivemby_refresh(target_path, source=source)

    def _schedule_once_job(
        self,
        job_id: str,
        job_name: str,
        func: Any,
        delay_seconds: int,
    ) -> bool:
        add_fn = getattr(scheduler_sdk, "add_plugin_once_job", None)
        if not callable(add_fn):
            return False
        try:
            ok = bool(
                add_fn(
                    self.__class__.__name__,
                    job_id,
                    func,
                    job_name,
                    delay_seconds=delay_seconds,
                )
            )
            if ok:
                with self._lock:
                    self._pending_job_ids.add(job_id)
            return ok
        except Exception as err:
            logger.warning(
                f"[{self.__class__.__name__}] 注册一次性延迟任务失败，降级立即执行: {err}"
            )
            return False

    def _trigger_drivemby_refresh(
        self, target_path: str, source: str
    ) -> tuple[bool, str]:
        """调用 Drivemby /api/hooks/refresh 接口。"""
        if not self._refresh_token:
            msg = "未配置 Drivemby API 令牌"
            self._append_history(
                action=f"刷新({source})",
                target=target_path,
                status="失败",
                detail=msg,
            )
            return False, msg

        url = f"{self._drivemby_base_url}/api/hooks/refresh"
        body: dict[str, Any] = {"path": target_path}
        if self._drive:
            body["drive"] = self._drive

        headers = {
            "Authorization": f"Bearer {self._refresh_token}",
            "Content-Type": "application/json",
        }

        try:
            res = RequestUtils(headers=headers, timeout=15).post_res(
                url=url, json=body
            )
            if res is None:
                detail = "请求无响应（网络或超时错误）"
                logger.warning(
                    f"[{self.__class__.__name__}] Drivemby 刷新失败 ({target_path}): {detail}"
                )
                self._append_history(
                    action=f"刷新({source})",
                    target=target_path,
                    status="失败",
                    detail=detail,
                )
                return False, detail

            if 200 <= res.status_code < 300:
                detail = f"HTTP {res.status_code}"
                logger.info(
                    f"[{self.__class__.__name__}] 已触发 Drivemby 增量刷新: {target_path}"
                )
                self._append_history(
                    action=f"刷新({source})",
                    target=target_path,
                    status="成功",
                    detail=detail,
                )
                return True, detail

            snippet = (getattr(res, "text", "") or "").strip()[:160]
            detail = f"HTTP {res.status_code}: {snippet}" if snippet else f"HTTP {res.status_code}"
            logger.warning(
                f"[{self.__class__.__name__}] Drivemby 刷新返回异常 ({target_path}): {detail}"
            )
            self._append_history(
                action=f"刷新({source})",
                target=target_path,
                status="失败",
                detail=detail,
            )
            return False, detail
        except Exception as err:
            detail = str(err)[:160]
            logger.error(
                f"[{self.__class__.__name__}] 调用 Drivemby 刷新接口异常: {detail}"
            )
            self._append_history(
                action=f"刷新({source})",
                target=target_path,
                status="异常",
                detail=detail,
            )
            return False, detail

    @classmethod
    def _format_webhook_message(
        cls, payload: dict[str, Any]
    ) -> tuple[str, str, str]:
        """解析 Drivemby 入库 Webhook JSON 并格式化为推送标题与正文。"""
        event_name = str(payload.get("Event") or "library.new")
        raw_title = str(payload.get("Title") or "").strip()
        description = str(payload.get("Description") or "").strip()
        date_str = str(payload.get("Date") or "").strip()
        server_name = str((payload.get("Server") or {}).get("Name") or "Drivemby")
        item = payload.get("Item") or {}

        item_type = str(item.get("Type") or "")
        item_name = str(item.get("Name") or "").strip()
        series_name = str(item.get("SeriesName") or "").strip()
        season = item.get("ParentIndexNumber")
        episode = item.get("IndexNumber")
        provider_ids = item.get("ProviderIds") or {}
        tmdb_id = str(provider_ids.get("Tmdb") or provider_ids.get("tmdb") or "").strip()

        ep_code = ""
        if isinstance(season, int) and isinstance(episode, int):
            ep_code = f"S{season:02d}E{episode:02d}"

        if item_type == "Episode":
            base_name = series_name or item_name or "未知剧集"
            target_label = f"{base_name} {ep_code}".strip()
        else:
            target_label = item_name or raw_title or "未知媒体"

        title = raw_title or f"新入库：{target_label}"

        lines: list[str] = []
        if description:
            lines.append(description)
        elif item_type == "Episode" and ep_code:
            lines.append(f"《{series_name or item_name}》{ep_code} 已入库")
        elif target_label:
            lines.append(f"《{target_label}》已入库")

        lines.append(f"来源：{server_name} · {cls._format_event_label(event_name)}")
        if tmdb_id:
            tmdb_kind = "tv" if item_type == "Episode" else "movie"
            lines.append(f"TMDB：https://www.themoviedb.org/{tmdb_kind}/{tmdb_id}")
        if date_str:
            lines.append(f"时间：{cls._format_iso_time(date_str)}")

        return title, "\n".join(lines), target_label

    @staticmethod
    def _format_event_label(event_name: str) -> str:
        mapping = {
            "library.new": "新入库",
            "library.updated": "片库更新",
            "test": "测试通知",
            "webhook.test": "测试通知",
        }
        key = event_name.strip().lower()
        return mapping.get(key, event_name.replace(".", " / "))

    @staticmethod
    def _format_iso_time(date_str: str) -> str:
        raw = date_str.strip()
        if not raw:
            return ""
        try:
            normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            dt = datetime.fromisoformat(normalized)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return raw

    @classmethod
    def _extract_target_path(cls, event_data: dict[str, Any]) -> str:
        """从 MoviePilot TransferComplete 事件数据中提取目标目录路径。"""
        transferinfo = event_data.get("transferinfo")
        candidate = ""

        if transferinfo is not None:
            target_diritem = cls._get_field(transferinfo, "target_diritem")
            if target_diritem is not None:
                candidate = str(cls._get_field(target_diritem, "path") or "").strip()

            if not candidate:
                target_item = cls._get_field(transferinfo, "target_item")
                if target_item is not None:
                    candidate = str(cls._get_field(target_item, "path") or "").strip()

            if not candidate:
                file_list_new = cls._get_field(transferinfo, "file_list_new") or []
                if isinstance(file_list_new, list) and file_list_new:
                    candidate = str(file_list_new[0] or "").strip()

        if not candidate:
            for key in ("target_path", "file_path", "path"):
                val = event_data.get(key)
                if val:
                    candidate = str(val).strip()
                    break

        if not candidate:
            return ""

        normalized = candidate.replace("\\", "/")
        _, ext = posixpath.splitext(normalized)
        if ext.lower() in _VIDEO_EXTENSIONS:
            normalized = posixpath.dirname(normalized)
        return normalized.rstrip("/") or "/"

    def _match_prefix_filter(self, path: str) -> bool:
        if not self._path_prefix_filter:
            return True
        prefixes = [
            line.strip().replace("\\", "/").rstrip("/")
            for line in self._path_prefix_filter.splitlines()
            if line.strip()
        ]
        if not prefixes:
            return True
        return any(path == prefix or path.startswith(f"{prefix}/") for prefix in prefixes)

    def _apply_path_mapping(self, path: str) -> str:
        if not self._path_mapping:
            return path
        for line in self._path_mapping.splitlines():
            line = line.strip()
            if not line or ":" not in line:
                continue
            src, dst = line.split(":", 1)
            src = src.strip().replace("\\", "/").rstrip("/")
            dst = dst.strip().replace("\\", "/").rstrip("/")
            if not src:
                continue
            if path == src:
                return dst or "/"
            if path.startswith(f"{src}/"):
                return f"{dst}{path[len(src):]}"
        return path

    def _append_history(
        self, action: str, target: str, status: str, detail: str
    ) -> None:
        now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            history: list[dict[str, Any]] = list(self.get_data("history") or [])
            history.insert(
                0,
                {
                    "time": now,
                    "action": action,
                    "target": target,
                    "status": status,
                    "detail": detail,
                },
            )
            self.save_data("history", history[:_MAX_HISTORY])

    @staticmethod
    def _get_field(obj: Any, key: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(key)
        return getattr(obj, key, None)

    @staticmethod
    def _parse_non_negative_int(value: Any, default: int = 10) -> int:
        try:
            parsed = int(str(value).strip())
            return max(0, parsed)
        except (TypeError, ValueError):
            return default
