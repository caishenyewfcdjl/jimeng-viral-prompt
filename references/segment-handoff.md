# 长片分段复刻与同镜续拍

## 长片制作流程

**全片超过 30 秒就分段制作，段数由实际片长、台词和可用接点共同决定。** 如果所选模型单次只能生成更短的视频，按更短的上限执行。恰好达到上限可以单段完成。30 秒是项目的制作规则，和原片的读取时长分开。

1. **完整拉片。** 先完成[原片独立复核](source-audit.md)，沿用已复核计划。分段时核验原片指纹对应的计划、说话人、动作和接触时点。 先看完整原片，前 3 秒加密取帧。逐镜记录全片秒数、景别、运镜、人物站位、动作起落、产品状态、说话人和原声。逐句核对语气和动作，区分画内开口与画外续说。
2. **排全片脚本。** 对照原片和新文案试读，留出气口、动作、反应和收尾。出现拥挤或需要改词、改时长时标出具体区间，按任务约定送审。脚本确认和视频生成授权分别记录。
3. **全片选接点。** 先找能完整收句的真实切镜，再找有画面证据的同镜动作交接点。若尾段低于模型最短时长，向前重选切点。没有合法切法时列出冲突，不强切、不漏尾、不倍速。
4. **准备每段参考。** 全片共用角色、商品和声线基准。每段按实际出镜和素材权限准备分镜、人物、包装、音色及接画参考。需要 12 格时逐段编号，逐格标时，连续推镜不因换格而切镜。只允许产品图时不加入其他媒体。
5. **交付所有段。** 全片超过 30 秒时，先给离线页面、完整 ZIP、全部提示词和分组总表。选段查看独立提示词、上传顺序和配音表。段内从 0 秒计时，同时给全片时间。写清首帧动作、视线、情绪、台词起音和末帧，不依赖模型记住其他段。
6. **逐段生成与接画。** 获准生成后，逐段检查实际成片。连续镜头从有效末帧、运动方向、速度和尾音接起。计划切镜则保持目标构图。每段都对照全片基准，避免接力越拍越偏。接不上时只重做受影响的分镜或段落，复查前后两个接点。
7. **拼接验收。** 按全片时钟拼接。共 N 段就检查 N−1 个接点，逐句听有无重复、截字、串声或出镜不张嘴，检查手指、包装、机位、跳切和叠字。确认首尾、总时长及文案完整，再交付成片。

假设上限 30 秒、下限 5 秒，且举例的切点都能接画和收句：

| 全片 | 一种可行排法 | 应检查的接点 |
|---|---|---|
| 30 秒 | 30 秒 | 0 |
| 31 秒 | 26 秒＋5 秒 | 1 |
| 70 秒 | 30 秒＋30 秒＋10 秒 | 2 |
| 700 秒 | 23 段各 30 秒＋末段 10 秒 | 23 |

这些数字用于核对覆盖范围。实际切点受台词和动作约束，段数可能更多。

## 分段交付页

沿用下方命令，按全片实际秒数自动决定交付方式。超过 30 秒时，在输出目录生成以下四个入口。恰好 30 秒或更短保留原有交付方式。所有段落的原始审稿文件和指纹仍留在工作目录。

- **打开我.html** 可离线切换段号和模式。核对全片时间、段内时长、接画要求及素材，点击图片看大图，音视频可本地预览。复制按钮只取当前提示词，剪贴板不可用时手动复制选中的正文。
- **即梦分段交付.zip** 包含网页、正式及可用备用提示词、分组总表、每段配音、上传顺序和本段绑定的素材。请完整解压，单发 HTML 会缺少素材。工作底稿、未绑定素材及取证文件不打包。选用视频接画会包含所绑定的整份视频，提示词引用区间不会裁剪源文件。只在获准范围内分享。
- **全部提示词.txt** 按段收录正式正文。**分组总表.txt** 供核对时长、接点、文件和上传顺序。先检查已选模式，再在即梦按本段清单重新绑定，不会自动上传、调用模型或提交付费任务。

交接表可用 `title` 设置片名，镜头的 `title` 可标注该镜起始的段落标题。分镜素材默认 12 格，16 格素材在该素材项注明 `"grid_size": 16`。格号必须有序，镜内动作按格推进，不按格切镜。

有绑定素材时另编译纯文字备选，移除媒体引用，保留人物、声音和状态描述。单图补拍只覆盖该图对应的连续完整镜头，从零重新计时，按需重排编号。跨句、镜头不连续或不满足最低时长时，页面提示整段补拍。逐段接画若换用实片末帧，按下方核验交接证据后输出新版本，重新交付四个入口。

## 新任务默认使用 v2

从[全片计划](prompt-contract.md)和交接证据生成独立分段包。`segment_plan.py` 省略 `--max-duration` 时默认 30 秒，传入更大值仍按 30 秒，传入更小值按更小值。以下复核命令仅适用于第一段实际接点为 30 秒的示例，其他段用各自的局部接点。

```sh
python scripts/segment_plan.py --plan plan.json --continuity continuity.json --max-duration 30 --min-duration 5 --output takes-v1
python scripts/segment_review.py --plan takes-v1/segment-001/plan.json --video first.mp4 --join-at 30 --output review-1
```

若平台没有最短时长要求，省略 `--min-duration`。工具在满足上下限的全部路径里先选段数少的，再优先真实切镜，同等条件下尽量晚切。对白可以跨画面，禁止跨生成段。一句超出单段容量时先标清冲突，按已听到的停顿和用户确认的文字重新划分发声单元，拼接仍须一字不差。

### 每段独立编排

1. 以首帧、接点前后帧及人物和产品清晰图建立下文的 `entities` 和 `boundaries`。每次生成独立读入本段资料，提示词中写明当下姿态、动作方向、焦点、光线、声场和第一句起音。禁止用“延续上一段”代替这些信息。
2. 给 `continuity.json` 增加下面的字段。例子中的文件和散列只是占位，Agent 按已获准上传的真实素材填写。全片稳定描述用 `stable_setup`，不得复制全片时长、总镜数、旧上传编号或不属于本段的效果要求。每个镜头的 `on_screen` 填入实际可见的登记主体。画外说话人和只闻其声的角色不列入画面。

```json
{
  "schema_version": 2,
  "stable_setup": "竖屏9:16，暖色侧光，写实生活质感。",
  "reference_mode": "multimodal",
  "entities": {"店员":"短发，绿色围裙","商品":"白色方盒，银色小盖"},
  "voices": {"店员":"明亮女声，普通话，自然换气，句尾干脆"},
  "on_screen": {"a":["店员"],"b":["店员","商品"],"c":["商品"],"d":["店员"]},
  "assets": [
    {"role":"character","entity":"店员","file":"host.png","sha256":"实际文件散列"},
    {"role":"product","entity":"商品","file":"pack.png","sha256":"实际文件散列"},
    {"role":"sound","entity":"店员","file":"voice.wav","sha256":"实际文件散列"},
    {"role":"storyboard","file":"board.png","sha256":"实际文件散列","cells":{"b":[1,2],"c":[3]}}
  ]
}
```

3. 角色名与 `speaker`、`voices` 逐字相同。每名角色只指定一份基准声线，同一个人画内说话、画外继续、再次出镜时沿用。选声音清晰、无他人串话的获准音频。需要达到严格声线一致时，优先保留获准的连续原声或统一录制整条对白，再按时间表核对画内开口。音频参考只控制音色，不能照读样本。没有声音参考时明确记录仅用文字描述。`product_image_only` 仅允许产品图，`text_only` 使用空的 `assets`，两种模式都不引用未给出的图、视频或音频。
4. 表演按[逐句规则](performance-direction.md)绑定。跨镜整句在 `text` 保留一次，另用 `speech_by_shot` 逐字分配。例如 `{"b":"今天，","c":"也很好。"}` 拼合为“今天，也很好。”。b 镜本人开口，c 镜只见商品时同一声线继续。对照 `visibility` 与 `on_screen`，有台词的出镜人由本人发声，禁止让听者代说。镜头内可有多个关键帧，按同一镜头的动作连续过渡，分镜格不单独触发切镜。
5. 提示词只放本段时间，原始时码写在计划字段中。拉片工具的 `(首态 31s)`、`(31–32s)`、`(末态 32s)` 会随镜头换算。其余自由文本不写绝对时点、图号和跨段指代。字音同步事件用 `performance[].sync`。产品图只校对实物，不能把包装说明变成新增台词、功效或操作。

### 真实切镜与连续镜头

真实切镜用 `mode: "cut"`，按新机位写 `incoming`。同一镜头超过上限时，先在 `parts` 中按有证据的连续动作划分子区间。区间无缝覆盖整个镜头，原镜号不变。每个需要用作接点的内部时点另给 `boundaries` 记录，`mode: "continue"`，两侧状态相同，`motion` 写运动轴、速度和焦点。不能把旧机位的尾帧强塞给一次正常换景。下面的两项是一个连续镜头的示意。

```json
{
  "parts": {"long":[
    {"start":0,"end":25,"visual":"店员移到窗边，双手托住白盒。","camera":"正面中景沿轴线推进。"},
    {"start":25,"end":37,"visual":"托盒高度不变，抬眼看向镜头。","camera":"继续缓推到胸部近景。"}
  ]},
  "boundaries": [{
    "time":25,"mode":"continue","motion":"镜头沿窗台水平等速向前，焦点落在脸上。",
    "outgoing":{"店员":"窗边低头，双肘贴身","商品":"盒盖合拢，正面朝前"},
    "incoming":{"店员":"窗边低头，双肘贴身","商品":"盒盖合拢，正面朝前"},
    "evidence":[{"file":"pose.png","sha256":"实际文件散列"}]
  }]
}
```

首次拆段允许先用状态描述出草稿。拿到成片后用[成片复核](segment-review.md)核实接点。连续镜头的边界可增加一个 `anchor`。用原计划和更新后的交接表重新打包到新目录，只生成待补的区间。

- 首选 `{"kind":"review","file":"review-1/review.json","sha256":"报告散列"}`。程序检查前段计划、报告及原尺寸交接图的散列，并确认接点未因黑尾回退、未截入对白，随后将 `handoff.png` 列入后段清单。报告本身不上传。指定 `--join-at` 时使用本段局部时间。
- 也可用 `{"kind":"image","file":"pose.png","sha256":"图片散列"}`，或 `{"kind":"video","file":"motion.mp4","sha256":"视频散列","start":3.5,"end":5}`。视频时点按参考素材时间，使用结束点前的动作，不复播原声或被舍弃的尾巴。先查看有效时段。只修一段的后半时，保留前半不动，补拍计划从 0 秒开始，在交接表顶层放图或视频 `anchor`。
- 同一张分镜图按阅读顺序标 1—12 格，声明 16 格时可标到第 16 格，一个镜头可以引用多格。跨生成段的同镜续拍要把格号分配到各子动作。例如整镜的 `cells` 为 `{"long":[1,2,3]}`，在 `parts.long` 的两项中分别加 `"cells":[1,2]` 和 `"cells":[3]`，避免提前出现收尾画面。

### 输出与复核

`timeline.md` 用于全片审稿，列出本段与全片时间、切点、语速和每镜字词。`segments.json` 保存文件指纹和交接证据。每个子目录含局部 `plan.json`、可直接复制的 `prompt.md`、`uploads.md`、`assets.json` 和 `audio.md`。图片、视频、音频在各段分别从 1 编号。按当段清单在生成界面绑定实际素材，复制提示词不会自动上传。`audio.md` 只交接文字和时点。播放成片检查口型、声线、切镜、手部与包装后再接下一段。

仓库根目录运行 `python -m unittest discover -s tests -p test_long_form.py -v` 可复验不同片长和模型上限、700 秒全量导出、同镜续拍、重排素材和错误交接。所有生成包标记为草稿，不调用付费模型。

## 旧版与共有参数

旧版交接表没有 `schema_version` 时，仅支持已有镜头边界，保留旧全局说明供旧任务核对。新任务使用上面的 v2 字段和下列共有证据。

```sh
python scripts/segment_plan.py --plan plan.json --max-duration 8 --continuity continuity.json --output segments-v001
```

输出父目录须已存在，目标目录须不存在。工具在同一父目录临时准备全部内容，用发布锁防止同一工具并发覆盖，最后原子发布新目录。已有目录（包括空目录）拒绝覆盖。失败不留下可误认为完整的半份包。

每个 `segment-001/` 等目录含局部 plan.json 和可复制 prompt.md。`segments.json` 保存旧计划原始字节 SHA-256、分段绝对时间、局部时间、原镜号与台词 ID、交接状态和每个输出文件的指纹。声音、人物角色、镜头文字逐项保留，时间仅减去本段源片起点。全部生成段的台词按顺序拼接应与原文逐字相同，每句只出现一次。原计划文件不改动。

## continuity.json

多段独立生成需要对后段的首帧和前段末帧提供实际证据。不要从片头猜测后面的手持、位置、开盖、衣着或清洁状态。

- `base_sha256` 是原 plan.json 精确字节的 SHA-256，包括原空格和换行。
- `entities` 是实体 ID 到稳定外观描述的映射，涵盖需要跨段保持的角色和物体。只写身份、衣着、物体外观等稳定特征，持握、姿态、可见性和开合要放到每个切点状态，不能写成全片属性。
- `entity_evidence` 是文件证据数组，每项含 `file` 与 `sha256`。路径以 continuity.json 所在目录为基准，解析后的真实路径必须留在该目录内，包括绝对路径及符号链接；越界路径拒绝。证据按实际文件字节核验 SHA-256。
- `boundaries` 数组每项含真实切点 `time`、`outgoing`、`incoming` 与 `evidence`。outgoing 是切镜前末帧各实体状态，incoming 是切镜后首帧各实体状态。两者必须覆盖 entities 的全部 ID。实体未出镜时明确写“画外”或“未出现”，不能漏填后让模型猜测。

交接状态会按首帧/末帧范围加入对应段的提示词。源片切镜前后可以出现有证据的位置变化；工具不要求硬切两侧姿态完全相同，也不虚构转身、走位或连续拍摄动作来连接硬切。

没有分段或素材编排需求时无需 continuity。提供的证据文件变动、原计划指纹变化、重复或虚构切点都会拒绝。

## 可运行的合成契约例子

将下面代码保存为仓库根目录 `example_segment.py` 并运行 `python example_segment.py`。它在系统临时目录构造八秒双人对话、四秒真实切点和明确标注为合成的文本证据，用于验证接口。实作任务应换为从源片抽出的真实证据帧及核对后的状态。

```python
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')

root = Path(tempfile.mkdtemp(prefix='segment-contract-'))
plan = dict(
    duration=8,
    setup='母亲紫衣，儿子白衣，两人站在厨房。',
    authoritative_copy='多少钱？Twenty six yuan.',
    shots=[
        dict(id='s1', start=0, end=4, visual='儿子看向画外母亲提问。', camera='固定正面近景，直接切镜。'),
        dict(id='s2', start=4, end=8, visual='母亲持蓝瓶回答，标签朝向镜头。', camera='固定正面中近景。')],
    lines=[
        dict(id='l1', start=1, end=3, speaker='儿子', text='多少钱？', delivery='疑问上扬',
             audio_status='asr_unverified', visibility={'s1': '画内'}),
        dict(id='l2', start=5, end=7, speaker='母亲', text='Twenty six yuan.', delivery='肯定回答',
             audio_status='asr_unverified', visibility={'s2': '画内'})])
plan_file = root / 'plan.json'
dump(plan_file, plan)
frame = root / 'synthetic-frame.txt'
frame.write_text('Synthetic interface fixture, not a real source frame.', encoding='utf-8')
evidence = [dict(file=frame.name, sha256=hashlib.sha256(frame.read_bytes()).hexdigest())]
continuity = dict(
    base_sha256=hashlib.sha256(plan_file.read_bytes()).hexdigest(),
    entities={'mother': '同一紫衣母亲。', 'son': '同一白衣儿子。', 'bottle': '同一蓝色塑料瓶，白色瓶盖。'},
    entity_evidence=evidence,
    boundaries=[dict(
        time=4,
        outgoing={'mother': '位于画外。', 'son': '近景看向母亲，嘴闭合。', 'bottle': '画外，由母亲右手持有。'},
        incoming={'mother': '中近景回答。', 'son': '位于画外原位置。', 'bottle': '画内，由母亲右手持有，标签朝镜头。'},
        evidence=evidence)])
continuity_file = root / 'continuity.json'
dump(continuity_file, continuity)
subprocess.run([
    sys.executable, 'scripts/segment_plan.py', '--plan', str(plan_file),
    '--max-duration', '4', '--continuity', str(continuity_file),
    '--output', str(root / 'segments-v001')], check=True)
print(root / 'segments-v001' / 'segments.json')
```

此例输出两段，第二段源片 4—8 秒映射为局部 0—4 秒，母亲台词源片 5—7 秒映射为局部 1—3 秒。改为一条源片 3—5 秒的跨镜对白后，四秒上限内无法合法拆分，应失败而非重复对白。

所有结果标记 draft、semantic_review=unreviewed。structural_handoff_ready=true 仅表示结构可交接。结构和指纹验证不证明源片切点、描述、身份或状态已看图核实。旧版交接表仍需人工核对继承的 setup 中全片时长、镜头数量或全局姿态是否适合局部段。
