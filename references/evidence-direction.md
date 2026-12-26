# 从证据编译逐镜提示词

用于复杂复刻、多人对白、连续表演、换品适配和反复修订。新原片复刻先按[景别与运镜证据规范](jimeng-prompt.md)准备 director_contract: 1 与 detail_contract: 1，逐拍绑定原片起中落帧，旧 plan.json 可作历史复核；不要强迫用户填写结构文件。Agent 建立台账并按[独立质检](source-audit.md)复核后交付提示词，证据包留本地。

## 事实先于文案

沿用 `analyze_video.py` 的实测元数据和切点候选；实测不等于已观察。看原图/片段后才记录可见事实，听音后才记录可闻事实。将每条具体事实绑定镜号、绝对秒数、证据指纹和状态：

- `observed`：实际看见/听见。描述可见的眉眼、手势、视线、轨迹，而非凭外貌推测心理、职业或身份。
- `user_requested`：明确改编，有用户原话和本地请求记录。不能冒称原片已有；换品用途联动仍经 `check_fidelity.py` 的细粒度台账检查。
- `inferred`、`unknown`：留在缺口，不编入生成提示词。关键必保项仍未知时停止声称完整反推，可继续补证据或明确交付局部草稿。

用户明确要求补齐中断或缺失过程时，只在授权区间续写。用断点邻近实际帧锁定人物站位、左右手、道具朝向、接触面、支撑和未完成动作，先衔接该状态，再安排新增动作；另一附件不是同一情节时不强行拼接。新增过程、台词角色或结尾标为 `user_requested`，与已观察原片分开，交付说明新增区间和延长时长。用户说任务完成不等于提供了生成成片，更不能自动登记为质量通过或发布通用学习规则。

角色、道具、场景分配稳定 ID；身份描述与镜内状态分开。不要因为翻面、开盖、清洗或换镜头就换实体 ID，也不要凭一张正面产品图杜撰背面结构。自动声纹编号只是候选，不能自动认领画中人物。

每镜至少建立首态、相机、末态。有动作才记录动作；有表演才记录表演，不为填字段补动作。表演细分脸部、身体、视线和可闻语气，按实际发生时间分别建事实；不截断成固定六个节拍，不补统一的“惊讶→微笑”。主体运动、相机运动、剪辑变化各自记录，不能把走近写成推镜、把硬切写成转身。

## observations.json 契约

顶层字段：`schema_version:1`、`duration`、`setup`、`authoritative_copy`、`reference_mode`、`delivery`、`evidence`、`facts`、`shots`、`lines`。声音 `lines` 完全沿用 [交付契约](prompt-contract.md)，跨镜单句只存一次，保留原字和画内/画外关系。

| 字段 | 内容 |
|---|---|
| `reference_mode` | `product_image_only` / `multimodal` / `text_only`；描述实际提交给生成平台的素材，与内部取证分开 |
| `delivery` | 默认 `direct`；只有用户要先复述确认时用 `review_first`，该模式只导出待审计划，不出生成提示词。已有工作区确认/付费门禁继续遵守 |
| `evidence[]` | 唯一 `id`、相对或绝对 `path`、文件字节 `sha256`、`channel`。frame/clip/audio 还须 `start/end`，单帧两者相同；request/product_image 无源片时点 |
| `facts[]` | 唯一 `id`、`shot_id`、`role`、`status`、`text`、`start/end`、显式布尔 `temporal`、`evidence_ids`；可选 `entity_ids`。用户改编另须 `request_quote` |
| `role` | `initial/action/ending/performance/state/scene/camera/sound/transition`。`action` 必须 temporal=true；静态表情可为false，表情变化须true |
| `shots[]` | 安全的 `id`（英数字、下划线或连字符）、连续 `start/end`、按原片顺序的 `fact_ids`；每个事实只属于自己的镜头 |
| `required_anchors[]` | 从媒体独立挑出的必保事实 ID；未核实或缺失则拒绝编译，防止只检已写事实而漏掉关键视觉结果 |
| `entities[]` | 可选 `id/kind/identity/shot_ids`，kind 为 person/prop/scene；身份描述只存稳定特征，实际画面状态仍在 facts |
| `assets[]` | 真正会上传的素材：`id/kind/slot/role/evidence_id/description`。kind=image/video/audio，slot按各类型实际上传次序从1连续编号 |
| `open_questions[]` | `shot_id/start/end/question/next_evidence`。如“接触面是外底还是内底？需原尺寸邻帧”；导出待核实项及 focus-times，不自动关闭 |

动态事实至少要覆盖该事实区间的真实片段，或不同时刻且不同文件内容的邻帧。两帧只是最小结构证据，不能证明中间每个动作已看清。图片能支持产品结构/状态，不能证明源片动作或声音。文件指纹不能证明图片确实来自声明时点，操作者仍须核对来源、尺度和实际可见细节。静态首末态使用邻近实际首末帧，不拿中间画面冒充结尾。

顶层 `time_tolerance` 默认 0.12 秒，可显式设置为大于 0 且不超过 0.25 秒，用于证据时点与镜头边界的采样容差；不能靠放宽容差让中段画面冒充首末态。

只用产品图时，所有 assets 必须是 image + product；内部取证视频和帧不会自动变为 `@视频1` 或人物参考图。中文/英文写法的素材引用均须在资产表中存在。实物包装引用与首帧绑定是不同用途，海报不自动作为视频首帧或场景布局。

```sh
python scripts/reverse_package.py 任务目录/observations.json --audit 任务目录/audit.json --output 任务目录/direction-v001
python scripts/prompt_contract.py check 任务目录/direction-v001/plan.json 任务目录/direction-v001/prompt.md
```

超过 30 秒时 direct 返回 `needs_segmentation`，保留全片计划和证据，不生成整片提示词。按[长片流程](segment-handoff.md)准备交接证据，运行分段工具后逐段检查。review_first 始终先等审稿。短片 direct 输出 `plan.json/prompt.md`、`VIDEO.md` 导航、`timeline.md`、逐镜文件、实体表、待核实问题、补帧时间数组和指纹 manifest；使用新目录，不覆盖。VIDEO.md 只是本项目的渐进读取索引，**未声称兼容外部 videomd 规范**。所有输出仍需语义复核，不代表看片、审批或成片验收已完成。

待核实项可直接交给现有抽帧工具：

```sh
python scripts/analyze_video.py --input 原片.mp4 --output 任务目录/evidence-v002 --focus-times 任务目录/direction-v001/focus-times.json
```

## 可选双语与其他模型

默认只出中文即梦提示词。用户要英文视觉描述时才加 `--english`：必须显式提供 `setup_en`、每条可输出事实的 `text_en`、每个 asset 的 `description_en`、每句 `speaker_en/delivery_en`。缺项报错，不自动翻译、缩写或补文。两套路径使用同一事实 ID、时点及素材顺序，**对白 text 始终保持用户指定语言和原字**。中文结构标记与“无字幕”约束继续保留；这是英文视觉描述路线，不是自动把口播变成英文。译文是否等义仍待人工复核。

用户另要 Veo/Sora/Kling/Wan 等版本时，以同一事实表和原句台账适配其当前实际界面；保留顺序、时间、空间、表演、声音和结尾。先核实版本、参考输入、声音和时长能力，不导入上游历史硬上限或未经核实的 API 字段；本项目不捆绑这些平台的生成适配器。平台容纳不下时说明缺口，不自动压缩镜头、译对白或改节奏。需要独立分段时，每段带稳定身份和对应切分点的当前状态，不把片头姿势重复到后段。

## 交付前回查

先从原片列出必保锚点，再查事实是否记录，最后查可复制提示词的具体句子；不能只看“全部已有事实都被输出”。编译器保证事实未漏传及原文案拼接一致，不识别画面、不判断产品功效，也不能识别自然语言里的所有矛盾。状态联动、只改换品必需项、无叠字与正确说话人仍逐镜复核。

修订有效版本用 [局部修订](local-revision.md)。如修改事实层，重新编译并复核；如直接对 plan 作局部修订，以 revision.json 明确标记该分支，不把旧事实包称为已同步更新。
