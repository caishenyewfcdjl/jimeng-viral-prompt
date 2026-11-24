# 本机后台 AI 接入

`config/runtime.local.json` 的 `backend_ai_config` 指向仓库外的本机配置。`scripts/backend_ai.py` 读取 Windows 当前用户 DPAPI 加密的凭据，不读取飞书历史；首次取密钥由已授权 Agent 完成，不在配置、参数、日志或仓库中保存明文。

配置字段：`schema_version: 1`、`provider: agnes`、`base_url`（官方 apihub 的 com/cn 域名加 `/v1`）、`model: agnes-3.0-flash`、`credential_file`（加密文件绝对路径）。默认 `inference_enabled: false`，`account_tier: unknown`。

只读检查：

```sh
python scripts/backend_ai.py doctor --config /private/backend.local.json
```

目录认证通过只表示 Key 可访问模型目录；不表示推理已通过或剩余额度已查到。

启用推理须记录用户明确授权 `inference_consent`。免费模式要求 `account_tier: default`、`max_cost_usd: "0"`，并核对当天 UTC 日期 `free_price_checked_date`、`account_confirmed_date`。[官方价格页](https://www.agnes-ai.com/zh-Hans/docs/pricing)指出免费体验仅适用于 default；Agent Plan 按刊例价计费。目录读取不能代替套餐核实。

付费模式使用 `account_tier: agent_plan`、明确授权原话 `paid_consent`、正数每日美元估算预算 `max_cost_usd`、`daily_calls`（1–200）、`max_tokens`（1–4096）。用户授权自行选择预算时可按工作量设置，不再重复询问。发送前按模型上下文上限保守预留费用，成功后按实际 Token 用量和公布单价估算，未知请求保留预留额。每日调用数与预算同时生效；`account_billed_amount: unknown` 表示尚未核对供应商账单，不能把估算称为实扣金额或服务器硬限额。套餐折扣和 Credits 结算以平台为准。

价格配置 `pricing` 含 `source`（官方价格页）、`checked_date`、`input_per_million_usd`、`output_per_million_usd`。可启用 `auto_refresh_pricing: true`，后台每天从官方公开价格表刷新，不发送密钥；网页格式改变或无法访问时不猜价格，旧价格最多保留七天。也可执行 `refresh-prices --config ...` 手动核对。

文字请求含 `{"text": "本次需要分析的内容"}`。图片分析还须配置 `image_consent: true` 和专用 `image_roots`，请求 `images` 仅允许这些目录内最多六张 PNG/JPEG，解析链接后仍须在目录内，通过 data URI 直接发送给配置的供应商，不公开托管。执行并保存私有报告：

```sh
python scripts/backend_ai.py complete --config /private/backend.local.json --request /private/request.local.json --output /private/advice.local.json
```

后台视觉复盘使用 `backend_review.py --config ...`。配置 `review_enabled`、`review_root`、`feedback_config`、当前 `feedback_scope_sha256`、`reviews_per_run`（1–5），并将 review_root 纳入 image_roots。它只处理已授权反馈目录中绑定并成功捕获的成片，核对原片、产品图、实际提示词与结果哈希；原片缺失则明确缺证据。沿用真实 PTS 抽帧，前3秒加密抽样，再将带角色和时点的联系表及产品图交给模型。仅共享本案例已选字段及此范围内的视觉资料，不扫描普通下载目录或历史私信。

复盘报告通过 `review_events.py` 进入既有反馈队列，原有上传任务随后发送至已授权的飞书/GitHub目标。未提供音频保持 unavailable，全部对白检查为 unknown；抽样没有发现问题也不等于全片通过。模型报告只能提出具体可见偏差和待验证候选，不改原台词、不判 accepted、不激活规则。整个链路是自动抽样复盘与候选归档，不是全片视听验收或自动发布新规则。

每个新结果先分析，再由独立调用查看相同视觉证据复核草稿；两次调用都计入预算。复核明确排除原片字幕删除、实物包装文字、证据边框时码、允许的换人换品和用途适配等误报，不凭静帧没抽到某动作就断言缺失。两次结果和文件指纹均保留，任何一阶段格式或证据不足都不提交复盘；唯一可恢复的格式瑕疵是已知JSON对象缺一个起始大括号，仍须通过完整结构校验。已完成的阶段凭请求和输出指纹恢复，不重新调用模型。预算在发送前耗尽可留到下一预算日，网络结果未知则停止待查，不能混为同一种重试。

复核仍声称存在失败时，增加一次计费的定点大图复核：按所称RESULT秒数定位真实帧，始终补入末帧，附目标产品及可用原片对照；最多六图，不再只依赖联系表。每项失败须引用实际提供的RESULT图编号及与目标要求的冲突，缺证据降为unknown，不能用原片文字证明成片有字幕。此阶段仅修正案例观察，不输出新规则候选。每例最多三次调用，仍受每日共同预算与未知结果停调用约束。

Windows 可用 `install_backend_task.ps1 -Config <本机配置> -Python <绝对路径/pythonw.exe>` 安装当前用户登录期间每10分钟运行的任务；`-Remove` 删除任务。更改配置 `review_enabled: false` 停止后续复盘，`inference_enabled: false` 停止所有后续推理；已开始的网络请求可能完成。配置或反馈范围撤销后均需停止，不覆盖既有授权。计划任务使用本机当前用户，不保存密码、不提升权限。

每次请求发送前持久记录尝试并占用调用上限。网络异常、响应截断或状态不明时不自动重发；同内容请求（含图片指纹）再次执行会阻止，先核对回执。后台每个案例/成片版本只发起一次复盘，不因文件改名或重复定时触发增加调用。工具不会为重试自动切换模型、域名或服务。密钥不共享给其他安装者，也不写入 GitHub Secrets；其他用户各自配置。
