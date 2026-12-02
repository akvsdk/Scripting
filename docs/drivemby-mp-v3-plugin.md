# MoviePilot V3 × Drivemby 联动插件开发文档 (`DrivembyTool`)

> 目标仓库：`E:\Github\Scripting`（`https://github.com/akvsdk/Scripting`）  
> 目标宿主：MoviePilot V3（`>=3.0.0`，遵循官方 `MoviePilot-Plugins` V3 SDK 规范）  
> 目标后端：Drivemby（115 网盘为主，兼顾多网盘 / NAS 来源）

---

## 1. 背景与最终架构

本方案彻底去掉本地 Emby 扫库和 STRM 维护负担，让各组件只做自己最擅长的事：

- **MoviePilot V3（运行在 fnOS）**：只负责追剧、订阅、下载/转存和规范命名整理到 115 网盘，并通过已有消息渠道对接自有 Bot。
- **Drivemby（Max 会员）**：负责 115 网盘云端识别、刮削和标准 Emby 兼容播放接口（家里 fnOS 关机或故障也不影响外网播放）。
- **`DrivembyTool`（本仓自定义 MP V3 插件）**：打通 **整理完成秒刷 115** 与 **Drivemby 真入库后通过 MP Bot 推送通知** 的完整闭环。

```mermaid
flowchart LR
    MP["MoviePilot V3<br/>追剧 / 整理到 115"] -- "EventType.TransferComplete" --> P1["DrivembyTool 插件<br/>路径提取 + 防抖合并"]
    P1 -- "POST /api/hooks/refresh<br/>Bearer API 令牌" --> DMB["Drivemby 云端<br/>几秒内增量扫 115 识别"]
    DMB -- "入库 Webhook POST JSON" --> P2["DrivembyTool 插件<br/>/api/v1/plugin/DrivembyTool/webhook"]
    P2 -- "self.post_message()" --> Bot["MP 已配置的 Bot<br/>(TG / 企微 / 飞书等)"]
```

---

## 2. 仓库目录规划（直接复用 `akvsdk/Scripting`）

MoviePilot V3 识别第三方插件市场只需仓库根目录存在 `package.v3.json` 与 `plugins.v3/`，与现有 `egern/`、`quota-hub/` 目录完全兼容、互不冲突：

```text
E:\Github\Scripting\
├── egern/                                # 现有 Egern 小组件
├── quota-hub/                            # 现有 Quota Hub
├── docs/
│   └── drivemby-mp-v3-plugin.md          # 本文档
├── icons/
│   └── drivembytool.png                # 插件图标（可选）
├── package.v3.json                       # MP V3 插件市场索引
├── plugins.v3/
│   └── drivembytool/
│       ├── __init__.py                   # DrivembyTool 插件主类
│       └── README.md                     # 插件说明文档
└── tests/
    └── v3/
        └── drivembytool/
            └── test_plugin.py            # 单元测试（不放进 plugins.v3，避免同步到宿主）
```

> **V3 命名强约束**：
> - 插件主类名：`DrivembyTool`（对应插件 ID `DrivembyTool`）
> - 目录名：类名全小写 `plugins.v3/drivembytool/__init__.py`
> - 索引键名：`package.v3.json` 中键名为 `"DrivembyTool"`，且 `version` 与代码中 `plugin_version` 严格一致。

---

## 3. 核心功能设计

### 3.1 能力一：整理完成触发 Drivemby 秒级增量刷新

- **触发源**：监听 `EventType.TransferComplete` 事件（`@eventmanager.register(EventType.TransferComplete)`）。
- **路径处理**：
  - 从 `event.event_data` 提取整理后的目标路径（`transferinfo.target_diritem.path` 或文件路径的父目录）。
  - 支持可选的**路径前缀过滤/替换**（例如只对 115 目录生效，或将本地挂载前缀转为网盘路径；Drivemby 本身也支持带 `/CloudNAS/115/...` 挂载前缀）。
- **防抖合并（批量入库不刷爆接口）**：
  - 一次性整理整季剧集时，短时间会连续触发多次 `TransferComplete`。
  - 使用 V3 宿主提供的 `app.sdk.scheduler.add_plugin_once_job()` 延迟 5~10 秒合并同一目录的刷新请求，不自建线程或 `BackgroundScheduler`。
- **调用 Drivemby 刷新接口**：
  ```http
  POST https://drivemby.com/api/hooks/refresh
  Authorization: Bearer <API 令牌>
  Content-Type: application/json

  {
    "path": "/影视/剧集/剧名 (2026)",
    "drive": "pan115"
  }
  ```
  - `drive` 可选（多网盘时指定 `pan115`、`baidu` 或具体网盘 ID；单网盘可留空）。

### 3.2 能力二：接收 Drivemby 入库 Webhook → 复用 MP Bot 推送

- **暴露路由（`get_api()`）**：
  - `path`: `/webhook`
  - 最终地址：`https://<你的MP公网地址>/api/v1/plugin/DrivembyTool/webhook?apikey=<MP_API_TOKEN>`
  - `methods`: `["POST"]`
  - `auth`: `"apikey"`（使用 MP 自带 API Key 鉴权，不开放匿名访问；同时支持可选自定义 `webhook_secret` 二次校验）。
- **入参 Payload 契约（Drivemby 实际下发格式）**：
  ```json
  {
    "Event": "library.new",
    "Title": "新入库：剧名 S01E03",
    "Description": "《剧名》第 1 季第 3 集已加入片库",
    "Date": "2026-10-01T08:00:00.000Z",
    "Server": {
      "Name": "Drivemby"
    },
    "Item": {
      "Type": "Episode",
      "Name": "剧名",
      "SeriesName": "剧名",
      "ProviderIds": {
        "Tmdb": "12345"
      },
      "ParentIndexNumber": 1,
      "IndexNumber": 3
    }
  }
  ```
- **事件解析与推送逻辑**：
  1. 兼容 `Event == "library.new"` 以及控制台「发送测试」的测试事件。
  2. 解析 `Item`：
     - `Type == "Episode"`：拼接 `SeriesName` + `S{ParentIndexNumber:02d}E{IndexNumber:02d}`；
     - `Type == "Movie"`：展示 `Name`；
     - 附带 `Server.Name`、`Description` 与 `ProviderIds.Tmdb` 链接/编号。
  3. **海报补全（可选开关）**：若配置开启且存在 `ProviderIds.Tmdb`，通过 MP 宿主能力或缓存查询 TMDB 海报图作为消息配图（查不到则降级纯文本，不阻塞推送）。
  4. **消息下发**：直接调用 `_PluginBase.post_message()`：
     ```python
     self.post_message(
         mtype=NotificationType.MediaServer,
         title=title,
         text=text,
         image=poster_url,
     )
     ```
     自动复用 MoviePilot 里已经配置好的 Telegram / 企微 / 飞书 / Bark 等 Bot 渠道。
  5. **历史记录**：通过 `self.save_data("history", ...)` 保存最近 50 条入库/刷新记录，在插件详情页 `get_page()` 中以表格展示。

### 3.3 能力三：手动触发与远程命令

- **配置页「立即刷新一次」开关**：勾选保存后通过 `add_plugin_once_job()` 触发一次指定 `default_refresh_path` 的增量扫描，便于部署后立刻验证 API 令牌是否有效。
- **远程命令（`get_command()`）**：注册 `/drivemby_refresh`（触发默认目录增量刷新并回执结果），方便直接通过 Bot 手动催刷。

### 3.4 二期可选扩展（后续迭代）

- **Drivemby 片库统计卡片（`get_dashboard()`）**：使用邮箱 + 连接密码调用 `POST /emby/Users/AuthenticateByName` + `GET /emby/Items/Counts`，在 MP 首页展示 Drivemby 电影/剧集数量与最近刷新时间。
- **MP 媒体库查重桥接**：若需要 MP 追剧直接查 Drivemby 是否已有片源，可按需扩展定时同步或轻量 Emby 查库适配。

---

## 4. 插件配置项设计（`get_form()`）

| 配置键 | 组件 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `enabled` | `VSwitch` | `False` | 启用插件 |
| `notify_enabled` | `VSwitch` | `True` | 接收 Drivemby 入库 Webhook 并推送到 MP Bot |
| `refresh_enabled` | `VSwitch` | `True` | MP 整理完成后自动通知 Drivemby 增量刷新 |
| `drivemby_base_url` | `VTextField` | `https://drivemby.com` | Drivemby 服务地址（一般保持默认） |
| `refresh_token` | `VTextField` | `""` | Drivemby 控制台「API 令牌与刷新通知」生成的令牌 |
| `drive` | `VTextField` | `pan115` | 指定网盘标识（如 `pan115`、`baidu`，留空则不传） |
| `delay_seconds` | `VTextField` | `8` | 批量整理防抖延迟（秒），合并短时间重复触发 |
| `path_prefix_filter` | `VTextarea` | `""` | 可选：仅当目标路径匹配这些前缀时才触发刷新（每行一个） |
| `path_mapping` | `VTextarea` | `""` | 可选：路径前缀映射，格式 `原前缀:目标前缀`（每行一条） |
| `webhook_secret` | `VTextField` | `""` | 可选：自定义校验参数（如填入，Webhook URL 需附带 `&secret=xxx`） |
| `default_refresh_path` | `VTextField` | `""` | 手动刷新 / `/drivemby_refresh` 使用的默认目录 |
| `onlyonce` | `VSwitch` | `False` | 保存后立即对默认目录执行一次刷新测试 |

---

## 5. V3 开发合规检查清单

开发实现时严格遵守 `MoviePilot-Plugins` V3 规范：

1. **稳定 SDK 导入**：优先使用 `app.sdk.plugin._PluginBase`、`app.sdk.events`、`app.sdk.logging.logger`、`app.sdk.network.RequestUtils`、`app.sdk.scheduler`；**禁止**在新代码中使用 `app.core.*`、`app.helper.*`、`app.utils.*`、`app.sdk._legacy`。
2. **无导入期副作用**：不在模块导入或类定义阶段发起网络请求、启动线程或写文件。
3. **虚拟分身安全**：使用 `self.__class__.__name__` 替代硬编码类名，状态统一走 `save_data()` / `get_data()` / `update_config()`。
4. **优雅停止**：`stop_service()` 中调用 `remove_plugin_once_job()` 清理未执行的防抖任务。
5. **敏感信息脱敏**：日志中不得打印完整 `refresh_token` 或 `apikey`。

---

## 6. 接入与部署步骤（开发完成后）

1. 将代码推送到 `https://github.com/akvsdk/Scripting`（`main` 分支）。
2. 在 fnOS 的 MoviePilot V3 环境变量 `PLUGIN_MARKET` 中追加本仓库地址：
   ```text
   https://github.com/akvsdk/Scripting
   ```
3. 在 MP 后台「插件市场」搜索并安装 **Drivemby 联动 (`DrivembyTool`)**。
4. 在 Drivemby 控制台「联动 / Integrations」页面：
   - 点击「创建令牌」，将令牌填入插件的 `refresh_token`；
   - 在「入库 Webhook」中填入：
     ```text
     https://<你的MP公网地址>/api/v1/plugin/DrivembyTool/webhook?apikey=<你的MP_API_TOKEN>
     ```
   - 点击「发送测试」，确认 MP 绑定的 Bot 收到测试推送。
5. 触发一次追剧整理（或勾选「立即刷新一次」），检查插件日志与详情页历史记录，验收全链路闭环。
