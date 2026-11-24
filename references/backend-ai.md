# 本机后台 AI 接入

`config/runtime.local.json` 的 `backend_ai_config` 指向仓库外的本机配置。`scripts/backend_ai.py` 读取 Windows 当前用户 DPAPI 加密的凭据，不读取飞书历史；首次取密钥由已授权 Agent 完成，不在配置、参数、日志或仓库中保存明文。

配置字段：`schema_version: 1`、`provider: agnes`、`base_url`（官方 apihub 的 com/cn 域名加 `/v1`）、`model: agnes-3.0-flash`、`credential_file`（加密文件绝对路径）。默认 `inference_enabled: false`，`account_tier: unknown`。

只读检查：

```sh
python scripts/backend_ai.py doctor --config /private/backend.local.json
```

目录认证通过只表示 Key 可访问模型目录；不表示推理已通过或剩余额度已查到。

启用文字推理前记录用户明确调用授权 `inference_consent`，核实账号为 `default`，记录当天 UTC 日期 `free_price_checked_date`、`account_confirmed_date`，设置 `max_cost_usd: "0"`、`daily_calls`（1–10）。[官方价格页](https://www.agnes-ai.com/zh-Hans/docs/pricing)指出免费体验仅适用于 default；Agent Plan 按刊例价计费。目录读取无法确认账号套餐，不能代替这项核实。日期过期停止推理，需重新核实；本地预算字段不能约束供应商账单，无法确认免费条件时保持关闭。

已授权文字请求仅含 `{"text": "本次需要分析的内容"}`。执行并保存私有报告：

```sh
python scripts/backend_ai.py complete --config /private/backend.local.json --request /private/request.local.json --output /private/advice.local.json
```

该入口目前只发送明确选中的文字；不自动发送历史对话、原片、成片或产品图。模型支持图像 URL 不等于本工具已具备视频和音频复盘能力。未提供音频必须保持 unavailable，报告只是 advisory_unverified，不自动判成片成功、不改台词或发布规则。需要后台视觉复盘时仍须配置媒体输入和相应授权及评价器，不能把连接配置完成称为自进化链路完成。

每次请求发送前持久记录尝试并占用调用上限。网络异常、响应截断或状态不明时不自动重发；同内容请求再次执行会阻止，先核对回执。工具不会为重试自动切换模型、域名或付费服务。密码不共享给其他安装者，也不写入 GitHub Secrets；其他用户各自配置。
