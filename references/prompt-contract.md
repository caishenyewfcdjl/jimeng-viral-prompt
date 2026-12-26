# 最终提示词检查

check_fidelity.py 的 user_edits 记录明确授权的单句或单字段修改。每项包含 kind（line/shot）、id、path、source、target、request_quote、evidence。line 的 path 固定为 ["text"]，shot 指向具体源字段。未列出的字段继续受保护。文件存在只证明资料可读，Agent 必须核对其内容，禁止整镜覆盖掩盖其他改动。

超过 30 秒或所选模型单段上限时，先建立全片计划，再按[分段交接](segment-handoff.md)逐段渲染和检查。整片用于核对，生成端只收单段。

建立 plan.json，包含 duration、setup、authoritative_copy、shots、lines。shots 每项有 id、start、end、visual、camera。visual 写出首帧、站位视线、表情、动作起落和局部物体状态，camera 写出景别机位、移动、入出画和切镜。全局只放稳定属性，朝向、开合和清洁完成状态按镜限定。

lines 每项有 id、start、end、speaker、text、delivery、audio_status、visibility。visibility 以每个相交镜头 id 映射为“画内”或“画外”。跨切镜说话只记录一次。authoritative_copy 由用户指定全文或源片指定品牌替换得到，必须与全部 lines.text 顺序拼接相同。

新建有对白的计划默认增加 `performance_contract: 1` 和 `lines[].performance`，字段与审核方法见[台词与表演联动](performance-direction.md)。节拍按镜完整覆盖原句区间，包含句意、情绪、语气、动作和注视对象，画内另含可见表情。旧计划仍能使用独立对白表。带 performance 却漏声明会报错。

跨镜时用 `lines[].speech_by_shot` 指定每镜原词，键与 `visibility` 覆盖的镜号完全一致，按镜头顺序拼接须逐字还原 `text`，包括标点。重音和同步点只能使用当镜读到的词。例如 `{"s1":"你看，","s2":"亮了！"}`，第一镜说话人正面出镜，第二镜切物体特写时同一声线接着讲。新建长片 v2 强制核对每条跨镜台词。结构检查不能替代对句意、神情、语气和动作的人工复核。

人工对照原片、需求核对 plan 后执行：

```sh
python scripts/prompt_contract.py render plan.json prompt-v001.md
python scripts/prompt_contract.py check plan.json prompt-v001.md
```

即梦每条以 4000 个 UTF-16 单元为限，包含换行、空格和标点。超限时 fit_prompt 依次缩减或删除末尾模板，正文与开头三句不变。正文仍超限时保留计划，按已审核边界重分段，不硬截断。check 按相同预算复算，任意手改仍会报错。

render 独占创建文件，保留旧版，自动从 `assets/default-prohibitions.txt` 附加默认禁止项；资源丢失或为空时停止，不静默漏项。check 比较交付全文，能发现交付阶段串角色、漏句、多句、重复、镜头和画外音变化，以及默认禁止项被删改。直接交付生成的提示词全文；验收结论、未核实事项等说明放在正文之外。估算语速拥挤只警示复核，不自动删字、加速或延长镜头。

当前 render/check 使用当前默认模板。模板升级后，旧提示词仍作为不可覆盖的历史提交证据保留；不能用当前模板差异冒充旧片的生成错误或事后修改旧提交。需要本轮采用新版默认项时另存新版本；模板检查只证明约束已进入交付，不证明模型执行成功。

检查证明交付遵循 plan。plan 本身错误需要原始视听证据核对。setup 和镜头描述中的口播意图、可见文字也需要人工审阅；不能将所有引号都当对白，或把实物标签都判为字幕。

复杂任务可用 [reverse_package.py](evidence-direction.md) 从带事实 ID、实体、时段、通道与指纹的证据台账编译本契约，减少分析层已确认细节未进入最终提示词的问题。已经有效的 plan 用 [revise_plan.py](local-revision.md) 做精确局部修订；新 revision.json 始终待复核。若输入夹带旧审批元数据，保留它也不构成新版本批准，不能以旧版状态冒充新版本已验收。
