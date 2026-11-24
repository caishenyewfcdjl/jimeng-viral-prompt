# 有限生成、评价与局部修订

`scripts/bounded_iteration.py` 提供有上限的适配器编排。默认只检查文件、配置和原计划，并渲染预览；不调用模型、不上传媒体、不自动启用任何全局规则。它复用 `prompt_contract.check/render` 和 `revise_plan.revise`，不改变这两个工具的契约。

适用于用户已选择模型、评价维度和局部修改范围的实验。实际模型调用由单独配置的适配器负责，本仓库不提供云端调用器。分数是适配器声明的数值，证据文件指纹只能证明所引用的文件存在且没有变化，不能证明评分准确、证据来自真实测量，或已经完成实片语义验收。所有候选、最佳项与分项始终标为 `unreviewed`。

## 本地预览与执行边界

```sh
python scripts/bounded_iteration.py --config iteration.json --output /absolute/task/preview-v001
python scripts/bounded_iteration.py --config iteration-authorized.json --output /absolute/task/run-v001 --execute
```

输出目录的父目录需已存在，输出目录本身必须不存在。已有目录一律拒绝，不覆盖、不续跑、不恢复未知调用。改变参考片、计划、模型版本、参数、权重、预算、适配器或补丁范围，必须使用新配置授权和新输出目录。即使配置不变，也不会自动重试失败或未知结果；先由调用方核对平台真实任务与费用。

预览的 `experiment.json.required_authorization_scope` 给出完整范围。只有实际已有授权时，才将该范围写入配置的 `authorization.scope`，并填写真实授权原话。工具检查配置声明与完整配置 SHA 是否一致，不独立证明原话确实来自用户，也不替代工作区的脚本确认或付费生成门禁。仅有 `--execute` 不足以运行。

## 配置

以下结构中的 SHA 和绝对路径需替换为实际值。Windows 也使用绝对路径，JSON 中可写 `C:/...`。`files` 必须包括可执行文件、脚本及 argv 中所有固定文件参数；哈希在预览和执行前核对，并在每次调用前后复核。

```json
{
  "schema_version": 1,
  "experiment_id": "kitchen-v001",
  "reference": {"path": "/absolute/task/reference.mp4", "sha256": "ACTUAL_SHA256"},
  "plan": {"path": "/absolute/task/plan.json", "sha256": "ACTUAL_SHA256"},
  "model": {
    "name": "USER_SELECTED_MODEL",
    "version": "EXACT_VERSION",
    "config": {"resolution": "USER_SELECTED_RESOLUTION"},
    "supports_seed": false
  },
  "evaluation": {"weights": {"action": 2, "camera": 1}, "target": 0.9},
  "limits": {
    "max_rounds": 3,
    "candidates_per_round": 1,
    "max_candidates": 3,
    "max_cost": "10.00",
    "currency": "CNY",
    "max_seconds": 300,
    "max_output_bytes": 33554432,
    "plateau": {"patience": 1, "min_improvement": 0.01}
  },
  "allowed_changes": [["shots", 0, "visual"], ["shots", 0, "camera"]],
  "protected_anchors": [
    {"path": ["shots", 0, "visual"], "text": "母亲站左侧"},
    {"path": ["shots", 0, "visual"], "text": "锅口朝上"}
  ],
  "adapters": {
    "generator": {
      "argv": ["/absolute/python", "/absolute/generate_adapter.py", "{request}", "{response}"],
      "files": {"/absolute/python": "ACTUAL_SHA256", "/absolute/generate_adapter.py": "ACTUAL_SHA256"},
      "cost_upper_bound": "2.00",
      "timeout_seconds": 60
    },
    "evaluator": {
      "argv": ["/absolute/python", "/absolute/evaluate_adapter.py", "{request}", "{response}"],
      "files": {"/absolute/python": "ACTUAL_SHA256", "/absolute/evaluate_adapter.py": "ACTUAL_SHA256"},
      "cost_upper_bound": "0.10",
      "timeout_seconds": 30
    }
  }
}
```

`rewriter` 可选，结构与其他适配器一致。不配置重写器时，第一轮候选比较后以 `no_rewriter` 停止，不自行改提示词。配置重写器时必须明确列出 `allowed_changes`。未列字段均冻结；只允许现有镜头的 `visual` 和 `camera` 字符串，不能改对白、说话人、人物清单、时长、镜头边界、音画归属等结构字段。

`protected_anchors` 必须显式提供数组，无已确认锚点时允许 `[]`。`text` 保持对应叶字段中原有片段的出现次数；也可用 `sha256` 替代 `text`，冻结整个标量，计算方式为 `sha256(bounded_iteration.canonical(value))`。已确认的角色、人数、产品形态、接触关系等，应以完整片段或冻结字段列入锚点。工具另保持对白中已知说话人名称在可修改描述中的出现次数。自然语言的同义改写、额外人物或隐含角色变化无法仅靠字符串证明，应继续实片审阅；不能把这些机械检查解释为角色语义已经通过。

只有平台明确支持种子时才设 `model.supports_seed=true`，并添加 `seed: {"start": 7, "stride": 3}`。第 n 个候选使用 `start + stride*(n-1)`，记录到候选及生成请求；不向评价器或重写器传生成种子。平台不支持时必须省略 `seed` 或置空，工具不伪装可复现。

上限：轮数 1–20，每轮候选 1–16，总候选 1–100；总时间大于 0 且不超过 86400 秒，单次超时不超过 300 秒；维度 1–32，权重为正有限数；输出总字节限 1 KiB–512 MiB，最多 2000 个文件，JSON 单文件不超过 4 MiB。预算和单次费用使用最多六位小数的非负十进制字符串；总预算必须大于零，免费适配器可声明 `"0"`。时间包括本地编排，正在运行的调用也受剩余时间约束。退出与清理可能增加少量墙钟时间。

授权结构如下，`scope` 应原样使用预览给出的对象，包含 `experiment_spec_sha256`。这个摘要覆盖除 `authorization` 外的完整配置，因而也覆盖模型参数、权重、种子、资源限制、文件 pins 和命令参数。

```json
{
  "authorization": {
    "execute": true,
    "request_quote": "实际已有的、涵盖模型调用和费用上限的用户授权原话",
    "scope": {
      "experiment_id": "kitchen-v001",
      "reference_sha256": "ACTUAL_SHA256",
      "plan_sha256": "ACTUAL_SHA256",
      "model_name": "USER_SELECTED_MODEL",
      "model_version": "EXACT_VERSION",
      "stages": ["evaluator", "generator"],
      "max_cost": "10.00",
      "currency": "CNY",
      "experiment_spec_sha256": "COPY_FROM_PREVIEW"
    }
  }
}
```

## 适配器协议

命令必须是 argv token 数组，不接受 shell 字符串、shell 可执行文件、`-c` 等内联代码参数、拼接占位符或凭据参数。`{request}` 与 `{response}` 必须各出现一次且独占 token；可选 `{workdir}`。所有子进程 `shell=False`，工作目录为该次调用的独占目录，stdin/stdout/stderr 关闭或丢弃，不把模型错误或凭据打印到终端。凭据应由受信适配器从已有授权的凭据存储读取，不放入配置、命令、响应或证据。凭据模式检测只是补充检查，不能识别任意编码后的秘密。

每次请求含 `stage`、锁定的 `reference/plan/prompt` 绝对路径与 SHA、`model`、固定 `weights`、`round`、`candidate_number`、`output_dir`、`cost_upper_bound` 和 `currency`；评价与重写请求另含候选路径/SHA，重写请求另含分项证据、补丁允许范围和保护锚点。适配器需在本目录写入响应与产物；返回的路径必须为目录内的相对常规文件，拒绝绝对路径、`..`、符号链接及越界解析。

生成器响应示例：

```json
{"status":"complete","artifact":"candidate.mp4","actual_cost":"2.00"}
```

评价器需绑定本次候选与参考 SHA，每个配置维度恰好一次，分数范围 `[0,1]`，每维至少一份本目录内非空证据及实际 SHA：

```json
{
  "status":"complete",
  "candidate_sha256":"ACTUAL_CANDIDATE_SHA256",
  "reference_sha256":"ACTUAL_REFERENCE_SHA256",
  "dimensions":{
    "action":{"score":0.65,"evidence":[{"path":"action.json","sha256":"ACTUAL_SHA256"}]},
    "camera":{"score":0.7,"evidence":[{"path":"camera.json","sha256":"ACTUAL_SHA256"}]}
  },
  "actual_cost":"0.10"
}
```

证据应区分实际测量、观察、推断与未知，并说明范围、方法、时间或帧引用。编排器只验证文件绑定与分数结构，不自行认定该声明真实。综合分为 `sum(weight*score)/sum(weight)`；不能用画质综合分代替对白、动作、实体与节拍的严格复刻验收。

重写器只能返回现有 `revise_plan` 格式的局部补丁，`base_sha256` 必须为请求中实际计划字节的 SHA；不能返回整份替换计划：

```json
{
  "status":"complete",
  "patch":{
    "base_sha256":"ACTUAL_PLAN_SHA256",
    "changes":[{
      "kind":"feedback",
      "path":["shots",0,"camera"],
      "before":"原字段完整文本",
      "after":"保留已确认锚点的局部修订文本",
      "reason":"对应证据显示的具体偏差",
      "feedback_quote":"实际反馈内容"
    }]
  },
  "actual_cost":"0.10"
}
```

需要额外参考素材或结构控制时，重写器可返回 `{"status":"needs_input","reason":"reference_assets"}` 或 `structural_controls`，停止并等待新的任务输入，不暗中放宽结构。反馈原话属于适配器声明，工具不会证明其来自真实审阅。

适配器必须同步完成、服从本次费用硬上限、不后台脱离、不自行重试、不写输出目录以外的文件。该工具是受信适配器的编排器，不是操作系统沙箱；不能约束恶意可执行程序、平台错误收费或脱离父进程的外部任务。大文件限制按运行中的磁盘扫描与完成后复核实现，可在检测前短暂超过声明限额；需平台/系统硬配额时由适配器或运行环境实施。不得将“停止新增调用”宣传成能撤销平台已受理任务。

## 预算、产物与终止

调用前将本次费用上界计入持久化账本，预留总和超过预算即拒绝启动。实际费用较低也不释放预留，避免把尚未结算或未知费用复用。`actual_cost` 可省略，此时实际费用为未知且保留上界；返回实际费用超过上界时如实记录并停止，不能伪造预算已满足。适配器需在请求平台前自行落实硬费用上限；编排器无法事后防止不诚实的收费声明。

`experiment.json` 保存原参考/计划/配置与适配器 SHA、模型、权重、限制、授权声明核对、每次调用的请求/响应引用、预留与已知实际费用、最佳候选与终止原因。每个 `candidates/NNNN/` 保留计划、提示词、生成产物、逐维分数与证据；每个 `revisions/NNNN/` 保留响应、有效补丁与校验回执。候选自身有费用上界和实际费用；重写费用计入实验总账。最佳项是最高有证据分的候选，相同分数保留较早版本，失败候选不会替换它。

停止原因包括目标分数（仍 `unreviewed`）、最大轮数/候选数、平台停滞、预算/时间用尽、缺重写器、缺素材/结构控制，以及适配器失败、超时、未知结果、证据错误、非法补丁、锚点变化、输入变化、资源越界。失败时保留候选、原响应、费用预留和此前最佳项，不自动重试。CLI 对执行失败返回 1，对正常有界停止或预览返回 0；读取账本才能区分达到目标、用尽预算及其他停止原因。

## 本地验证与来源

```sh
python -B -m unittest discover -s tests -p test_bounded_iteration.py -v
```

测试使用本地 Python 模拟适配器，生成器只复制输入文件，评分是显式模拟值。可用 FFmpeg 时额外创建 64×64、10 fps、0.4 秒的真实微型视频验证文件路径与 SHA 流转，仍不代表任何模型生成、视频相似度或实片语义通过。覆盖默认不执行、完整范围授权、pins、种子、费用预留、证据绑定、局部范围、锚点、未知/超时/异常保留、输出越界、预算/候选/停滞上限和旧目录保护。

设计前阅读 [LunarXuan 固定提交的优化协议](https://github.com/LunarXuan/video-prompt-reverse/blob/a36d41e109218bb016a5cf0fbfa2ca1168628bfb/references/optimization-loop.md)，采用锁定实验条件、证据评分与有限停止的思路。本实现独立编写，没有复制其代码、提示词、许可证或引入其模型；上游未声明许可证，不把公开可读理解为可复制许可。
