# 按源片切点分段交接

模型单次时长不足时使用 `scripts/segment_plan.py`。先完成源片真实切点、对白与说话人核对，再输入既有 prompt_contract 格式的 plan.json。工具只在该计划已有的真实镜头边界切分，不新增剪辑，不伸缩时间，不拆台词。同一句跨切镜的声音保留在同一生成段；如果所有可用边界都被连续对白穿过，或者单个镜头超过时长上限，则报告缺口。源音轨另行交接尚未实现。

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

没有分段需求时无需 continuity。多段情况下只从没有跨界对白且提供完整交接证据的真实切点中选择。提供的证据文件变动、原计划指纹变化、重复或虚构切点都会拒绝。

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

所有结果标记 draft、semantic_review=unreviewed。structural_handoff_ready=true 仅表示结构可交接。结构和指纹验证不证明源片切点、描述、身份或状态已看图核实。每段 manifest 都附 setup_review，提醒核对原样继承的 setup 中全片时长、镜头数量或全局姿态是否适合局部段；工具保留源文，不擅自改词。严禁把合成接口测试称为成片验收。
