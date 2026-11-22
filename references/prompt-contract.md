# 最终提示词检查

check_fidelity.py 的 user_edits 记录明确授权的单句或单字段修改。每项包含 kind（line/shot）、id、path、source、target、request_quote、evidence。line 的 path 固定为 ["text"]，shot 指向具体源字段。未列出的字段继续受保护。文件存在只证明资料可读，Agent 必须核对其内容，禁止整镜覆盖掩盖其他改动。

先建立 plan.json，包含 duration、setup、authoritative_copy、shots、lines。shots 每项有 id、start、end、visual、camera。visual 写出首帧、站位视线、表情、动作起落和局部物体状态，camera 写出景别机位、移动、入出画和切镜。全局只放稳定属性，朝向、开合和清洁完成状态按镜限定。

lines 每项有 id、start、end、speaker、text、delivery、audio_status、visibility。visibility 以每个相交镜头 id 映射为“画内”或“画外”。跨切镜说话只记录一次。authoritative_copy 由用户指定全文或源片指定品牌替换得到，必须与全部 lines.text 顺序拼接相同。

人工对照原片、需求核对 plan 后执行：

```sh
python scripts/prompt_contract.py render plan.json prompt-v001.md
python scripts/prompt_contract.py check plan.json prompt-v001.md
```

render 独占创建文件，保留旧版。check 比较交付全文，能发现交付阶段串角色、漏句、多句、重复、镜头和画外音变化。直接交付生成的提示词全文，限制说明放在正文之外。估算语速拥挤只警示复核，不自动删字、加速或延长镜头。

检查证明交付遵循 plan。plan 本身错误需要原始视听证据核对。setup 和镜头描述中的口播意图、可见文字也需要人工审阅；不能将所有引号都当对白，或把实物标签都判为字幕。

复杂任务可用 [reverse_package.py](evidence-direction.md) 从带事实 ID、实体、时段、通道与指纹的证据台账编译本契约，减少分析层已确认细节未进入最终提示词的问题。已经有效的 plan 用 [revise_plan.py](local-revision.md) 做精确局部修订；新 revision.json 始终待复核。若输入夹带旧审批元数据，保留它也不构成新版本批准，不能以旧版状态冒充新版本已验收。
