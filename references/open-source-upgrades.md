# 开源能力接入与验证

2026-11-23 核对 GitHub 现有实现、许可证、提交与依赖。运行能力通过单独安装的依赖调用；不将对方整库、提示词或模型权重复制进本项目，不改变本项目的归属。各第三方依赖继续遵守其原有许可证。本文件不是给本项目新增许可证。

## 选择结果

| 项目与核对版本 | 实际用途 | 本轮取舍 |
|---|---|---|
| [PySceneDetect v0.7.3](https://github.com/Breakthrough/PySceneDetect/tree/008aa740ba940cd6cbf9abe726f4127fc92f40fc)，BSD-3-Clause | 自适应阈值检测，降低快速运动造成的部分误切；近期维护 | **已接入运行 API**。可选 CPU 依赖，保留 FFmpeg 路径。候选切点必须看片确认 |
| [WhisperX](https://github.com/m-bain/whisperX/tree/8d8e43bf3698dd1df4b011c0f1a8dd1d468ae365)，BSD-2-Clause | 字级对齐、说话人编号、带时间戳 JSON；近期维护 | **已实现输出格式适配**，兼容 Whisper/faster-whisper 的 segments。未捆绑或运行 WhisperX 模型；声纹分离涉及额外模型及授权，编号不能代替真实角色 |
| [VBench](https://github.com/Vchitect/VBench/tree/fd18b3d055cb0fc6f066ca90fe2c3c8cbb698490)，Apache-2.0 | 主体/背景一致性、动作平滑等独立评价维度 | **采用分项审阅方法，独立实现本地对照工具**。未移植模型代码，未运行 VBench、未产出 VBench 分数；它的画质得分不能代替复刻忠实度 |
| [video-prompt-reverse](https://github.com/luozhilzh/video-prompt-reverse/tree/c14f99784f01eacfd22c6a90f3719ed318f04ba1)，MIT | 同类反推提示词 Skill，有运动和迭代维度 | **不导入提示词与增强模板**。其默认惊艳增强、风格变体与本项目严格保留要求不同，现有逐镜状态和用户改动契约更适合当前工作流 |

版本与提交固定供复核，不自动跟随上游主分支。更新依赖先跑实际解码正例与连续镜头负例。PySceneDetect 0.7.3 / OpenCV 4.13.0.92 在 Python 3.11 CPU 环境验证；基本功能仍只需 Python 3.10+、Pillow 与 FFmpeg。CI 基础路径另跑 Windows/Linux 的 Python 3.10/3.12。

## 自适应切镜与关键动作补帧

按需在隔离 Python 环境安装：

```sh
python -m pip install -r requirements-analysis.txt
python scripts/analyze_video.py --input 原片.mp4 --output 任务目录/evidence --detector pyscenedetect
```

`--detector auto` 优先使用已安装且版本兼容的 PySceneDetect；未安装时使用 FFmpeg，并将降级原因写入 manifest。显式指定 `pyscenedetect` 缺依赖时会报错；已安装但版本不兼容或执行出错时不会悄悄改走其他算法。`--detector ffmpeg` 始终可用。

可调 `--adaptive-threshold`（3.0）、`--min-scene-seconds`（0.12）、`--min-content-val`（15）。这些是检测参数，不能解释为切镜准确率。短镜头、闪光和快速移动仍须看连续证据。前 3 秒密帧、切点邻域、音轨和原有输出格式保留。

已有本机 `config/runtime.local.json.analysis_python` 时，Agent 使用该解释器运行 `analyze_video.py`，不只执行系统默认 Python 而漏用已安装依赖；没有配置时使用现有可用 Python。解释器路径不随 Git 分发。

`--focus-times focus-times.json` 接受秒数数组，在每个指定时点及前后 0.04 秒补帧。适用于从转录、动作或表情审阅发现的关键时点；总帧数超过限制会报错，不静默截断。保留旧证据，另用新输出目录。

## 现有转录导入

```sh
python scripts/transcript_timeline.py --transcript 原转录.json --manifest 任务目录/evidence/manifest.json --output 任务目录/audio-v001
```

可选 `--speaker-map 角色候选.json`（如 `{"SPEAKER_00":"妈妈"}`）与 `--copy-file 用户文案.txt`。文案文件按原字节对应的文字读取，换行和标点也参与对比；差异列出，不自动改任一方。

工具保留 `segments[].text`、字词文本、起止、原说话人编号及对齐置信信息。单句跨镜只记录一次，输出每镜相交区间。未对齐的字不伪造时点；词级说话人相互冲突时整段标为混合待核对，不直接套用一个角色。角色映射、画内画外、语气、停顿均待视听确认，ASR 永远不会自行升级成 `audio_verified`。

输出 `timeline.json` 与 `focus-times.json`；记录输入转录、音轨、manifest、可选文案和映射的 SHA-256。导入者选择音轨并不证明转录实际由该音轨产生，回执会明确这项关联未独立验证。工具不启动模型、不下载模型、不上传媒体，也不自动把转录替换为最终台词。核对后才能填写最终 `plan.json`。

## 原片与成片成对审阅

先对原片和成片分别拉片，再复用两个 manifest：

```sh
python scripts/paired_review.py --reference 原片证据/manifest.json --result 成片证据/manifest.json --output 任务目录/comparison-v001
```

自动覆盖首帧、前 3 秒、每段中点、候选切点两侧及片尾，生成并排联系表、`review.md`、逐项待审的 `comparison.json`。记录选中帧的指纹与采样时间偏差。默认按时长比例对齐，仅用于预览，不说明事件已匹配。

若两片节奏不同，先看片标事件节点，传 `--anchors anchors.json`：

```json
[
  {"reference":0,"result":0,"label":"开头"},
  {"reference":4,"result":7,"label":"同一次交接完成"},
  {"reference":10,"result":12,"label":"结尾"}
]
```

节点时间必须两侧严格递增，且包含实际时长端点；工具在节点间分段映射，不靠相同秒数或图像相似度宣称语义对应。上传产品和换人会改变视觉外观，不能把像素差当质量差。工具不替审阅者认定节点正确。

文案/说话人、切镜节奏、景别运镜、表演、产品使用、物体连续性、叠字、声音和主体/背景一致性分别审阅。静态采样无法证明全片无字幕、口型准确或动作持续稳定。所有项目初始 `unreviewed`，没有自动成功、综合分或规则激活。

对照文件只留在本地任务目录。完成真实审阅后，用现有 `review_events.py` 记录有证据的观察，再进入已授权的反馈闭环；生成对照页本身不产生成功案例或发布新规则。
