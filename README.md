# Scripting

个人 iOS / Egern 脚本、小组件、AGY 配额面板与 MoviePilot V3 插件集合。

## MoviePilot V3 插件市场

可将本仓库直接加入 MoviePilot V3 的 `PLUGIN_MARKET` 环境变量：

```text
https://github.com/akvsdk/Scripting
```

- **Drivemby 工具箱 (`DrivembyTool`)**：[`plugins.v3/drivembytool/README.md`](./plugins.v3/drivembytool/README.md) · [开发设计文档](./docs/drivemby-mp-v3-plugin.md)
  - MoviePilot 整理完成后按延迟防抖触发 Drivemby 增量刷新，并接收 Drivemby 入库 Webhook 转发至 MP 消息渠道。

## Egern 小组件

- **AGY 重置与余额（透明四卡版）**：[`egern/README.md`](./egern/README.md)
  - 模块导入链接：`https://raw.githubusercontent.com/akvsdk/Scripting/main/egern/agy-widget.yaml`
  - 脚本直链：`https://raw.githubusercontent.com/akvsdk/Scripting/main/egern/agy-widget.js`

## Quota Hub（AGY 配额面板 + CF Worker）

- 文档与配置说明：[`quota-hub/README.md`](./quota-hub/README.md)
- GitHub 仓库：<https://github.com/akvsdk/Scripting>
- Cloudflare Workers 控制台：<https://dash.cloudflare.com/?to=/:account/workers-and-pages>
- `quota-hub` Worker 设置（绑定 Git Integration）：<https://dash.cloudflare.com/?to=/:account/workers/services/view/quota-hub/production/settings>
- GitHub App 授权管理：<https://github.com/settings/installations>
