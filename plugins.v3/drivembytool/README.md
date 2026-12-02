# Drivemby 工具箱 (`DrivembyTool`)

面向 **MoviePilot V3** 的 Drivemby 双向联动插件：

1. **整理完成自动延迟刷新**：监听 `TransferComplete`，按配置的延迟时间（默认 10 秒，同目录自动防抖合并）调用 `POST https://drivemby.com/api/hooks/refresh`，让 Drivemby 在几秒内增量扫描 115 等网盘目录。
2. **入库 Webhook 转发至 MP Bot**：暴露 `POST /api/v1/plugin/DrivembyTool/webhook` 接口（`apikey` 鉴权 + 可选 Secret 校验），接收 Drivemby 新片入库回调并通过 MoviePilot 已配置的消息渠道（TG / 企微 / 飞书等）推送。
3. **手动测试与远程命令**：支持配置页勾选「保存后立即刷新一次」以及 Bot 发送 `/drivemby_refresh [路径]` 手动触发增量刷新。

## 安装方式

在 MoviePilot V3 的环境变量 `PLUGIN_MARKET` 中追加本仓库地址：

```text
https://github.com/akvsdk/Scripting
```

然后在 MoviePilot 插件市场搜索并安装 **Drivemby 工具箱 (`DrivembyTool`)**。

## 配置步骤

1. 在 Drivemby 控制台「联动 / Integrations」点击 **创建令牌**，将令牌填入插件配置页的 **Drivemby API 令牌**。
2. 网盘标识 `drive` 默认为 `pan115`（单网盘可留空），按需调整 **延迟刷新时间（秒）**。
3. 在 Drivemby 控制台「入库 Webhook」中填入：
   ```text
   https://<你的MP域名>/api/v1/plugin/DrivembyTool/webhook?apikey=<你的MP_API_TOKEN>
   ```
   若配置了自定义 `Webhook Secret`，在末尾追加 `&secret=<你的Secret>`。
4. 点击 Drivemby 控制台的「发送测试」，确认 MP 绑定的 Bot 收到入库推送。
