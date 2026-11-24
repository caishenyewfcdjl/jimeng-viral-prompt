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

## 2026-11-23 用户指定七项目专项核对

以下为固定提交的能力对照。全部新增代码和规范独立编写，没有捆绑或复制这些仓库的实现、提示词模板、宣传、作者信息或许可证文件。表中许可证仅说明核查到的上游状态，不改变其权利，也不是本项目新增协议。许可证未声明的项目不直接复制实现；CC-BY 内容不作删署名转载。

| 项目 / 固定提交 | 上游许可 / 最近推送 | 适用能力及落地 | 未迁移的默认行为 |
|---|---|---|---|
| [JuneYaooo/rea-video](https://github.com/JuneYaooo/rea-video/tree/a124acd4a02b3a9b72b9e7dedca5d1bfcda2a7b8) | Apache-2.0 / 2026-11-22 | 逐条事实与推断分离、表演节拍、跨镜实体、分层索引、问题驱动补证据；独立实现 reverse_package.py，运动证据见 motion_probe.py | 整套制作方式分类器、生成路由、模型下载与云端 VLM；不把其分类准确率当提示词还原率 |
| [zhengzhentao86/reverse-video-prompt](https://github.com/zhengzhentao86/reverse-video-prompt/tree/0f4ef647a1655f702a446e0ae8d688d8b6ccfb59) | MIT / 2026-07-17 | 主事件、摄影关系、人数、物理接触、音画同步与版本反馈；复用已有严格规范，本轮补字段级 revise_plan.py | 强制销售开头、添加证明镜头、猜台词、简化原剧情、个人推广与预设回传目标 |
| [LunarXuan/video-prompt-reverse](https://github.com/LunarXuan/video-prompt-reverse/tree/a36d41e109218bb016a5cf0fbfa2ca1168628bfb) | 未声明 / 2026-09-04 | 证据链接逐镜规格、关键锚点追踪、按同一事实表导出双语视觉描述；独立实现，不复制脚本 | 默认双语大报告、未经用户要求抽象或替换对白、固定其他模型时长和收费闭环 |
| [gnipbao/minimax-h3-video-reverse-skill](https://github.com/gnipbao/minimax-h3-video-reverse-skill/tree/2fd1cc182606b81b69e0a9dca31c6cc7c2e973af) | MIT / 2026-10-02 | 观察/未知分流、动作证据门槛、初末态检查、事实到最终文本不丢锚点；review_first 仅按用户选择 | 默认先确认阻挡直出、H3 专用三字段和 I2V 每镜单任务要求不强加给即梦 |
| [finnmckenty/seedance-prompter](https://github.com/finnmckenty/seedance-prompter/tree/2f6b36b9186e81dff9f79410eaf28001bae656b4) | 未声明 / 2026-10-14 | 上传素材顺序/用途绑定、镜头独立上下文、保留有效版本；assets 台账与字段级修订独立实现 | 浏览器 UI、API Key 存储、默认 Claude 或任何模型调用、把四格截图当完整视频理解 |
| [heloraai/Seedance2.0-Prompt-Optimizer-skill](https://github.com/heloraai/Seedance2.0-Prompt-Optimizer-skill/tree/3311ecca8c1c303e63a0099c10923a930487bf58) | MIT / 2026-02-25 | 主体/相机/光色/声音分维度查漏；在现有观察表及 evidence-direction.md 中采用原片证据展开 | 强制询问风格时长、套风格模板、静默替换品牌与原文案、历史平台参数上限 |
| [smixs/visual-skills](https://github.com/smixs/visual-skills/tree/61a60d317f0fa0c3dc98902e58a7cb178838ae3f) | CC-BY-4.0 / 2026-11-06 | 可执行景别/空间/身体动作描述、首末画面与镜内/跨段连续性；事实时段、实体 ID 与现有约束配合 | 新增环境压力/微动作/音效、导演风格参考、统一情绪弧、默认英文与过时平台限制 |

REA Video 的 [评测说明](https://github.com/JuneYaooo/rea-video/blob/a124acd4a02b3a9b72b9e7dedca5d1bfcda2a7b8/eval/RESULTS.md)主要评价制作方式和真实素材识别；样本量、缓存与调参边界均有披露，陌生带货素材工具层存在明显误判，音效和音乐来源也有限制。本轮未复现其模型评测，因此不能借用其分数宣传本项目还原率。当前 PATH 的 rea 属另一项目 rea-agents；本轮有限目录、默认及分析 Python、uv 环境未找到可调用的 rea-video/videomd，不把同名命令当已安装。没有为此安装整套带模型下载的依赖。

升级路径见[证据到导演描述](evidence-direction.md)、[局部修订](local-revision.md)和[运动证据](motion-probe.md)。本项目继续优先中文即梦直出；其他模型只在明确请求时从相同事实表适配当前界面，未提供收费生成集成。


## 2026-11-24 工具缺口补齐

上述能力筛选保留原有独立实现与不采用范围。本轮将此前仅有规范的四项能力落成可运行工具：实际帧 PTS 绑定及片尾取证、真实切点分段与跨段状态交接、即梦/通用/Veo/Sora/Kling/Wan 六种复制格式、有限轮次的生成—评价—局部修订编排。入口分别见 [帧时码](frame-timing.md)、[分段交接](segment-handoff.md)、[多模型导出](model-export.md)、[有限迭代](bounded-iteration.md)。

这些是本项目独立编写的工具，不捆绑上游实现或下载模型。多模型格式导出不是生成 API；默认编排只预览，后台 AI 适配器未在本轮接通。平台能力需用户所选实际版本的声明及核实；所有评分和候选保持待审，不自动发布学习规则。
