# v2 能力清单

本项目按需求独立实现。规范代表Agent应遵循的分析方法，脚本代表可执行工具；两者都不等于模型生成效果已通过实片验收。

| 能力 | 实现入口 | 验证方式 |
|---|---|---|
| 视频逐镜拆解与前三秒取证 | analyze_video.py、shot-analysis.md | v1真实样片证据可复用；v2采样测试 |
| 可选自适应切镜与关键时点补帧 | analyze_video.py、requirements-analysis.txt | 真实编码切镜正例、连续负例、10fps片尾回归；依赖缺失降级明确记录 |
| WhisperX/Whisper 已有转录导入 | transcript_timeline.py | 字级时点、跨镜区间、角色未知、混合说话人、逐字差异与文件指纹测试；不包含模型推理 |
| 原片/成片按事件对齐的并排证据 | paired_review.py | 不同时长、节点映射、帧量化偏差、保留旧结果测试；母子对话与健身样本本地运行，质量待逐项审阅 |
| 时间轴、证据、音频状态校验 | check_review.py | 缺证据/虚假音频状态/时间缺口反例测试 |
| 视频、帧序列、分镜输入 | prompt-adaptation.md | 合成行为场景评估 |
| 主事件、镜头意图、开场钩子、销售证明 | creative-controls.md | 剧情反转与产品演示场景评估 |
| 摄影关系、人数、商品显著性和连续性 | creative-controls.md | 佩戴产品和双人镜头场景评估 |
| 手机质感、职业与地区环境 | creative-controls.md | UGC及职业人物场景评估 |
| 工具接触、安装顺序、材料状态 | creative-controls.md | 施工/表面处理场景评估 |
| 力的传递、物理效果、倒影 | creative-controls.md | 物理效果与反射场景评估 |
| 按产品图最小适配使用部位，保护其余原片细节 | product-substitution.md、check_fidelity.py | 部位/朝向联动通过；附带改台词/镜头/工具、跨镜泄漏及缺证据反例拒绝 |
| 声音起点、声床、动作同步、台词密度 | audio-design.md | 有声/缺音频/时长冲突场景评估 |
| 用户提示词范例、模型与语言适配 | prompt-adaptation.md | 紧凑范例与静态证据场景评估 |
| 失败诊断、成功提炼、分级学习 | iteration-learning.md | 随机成功不宣称因果的场景评估 |
| 案例、学习卡、分享内容导出 | export_case.py | 不覆盖、字段选择、隐私隔离测试 |
| GitHub案例创建及后续更新 | sync_case.py | CLI适配、重复请求、目标绑定及故障模拟 |
| 飞书记录更新和授权附件上传 | sync_case.py | CLI适配、字段检查、附件授权及故障模拟 |
| 专用成片目录自动捕获 | case_events.py、auto_feedback.py | 原片排除、内容去重、未完成写入、授权范围和绑定不可变测试 |
| 有证据的复盘新版本 | review_events.py | 结果/参考/提示词绑定、未知声音状态、缺证据与假通过反例 |
| 学习候选快照、启用与回退 | learning_versions.py | 候选禁止启用、跨题材保留案例门槛、版本指纹及回退测试；语义结论仍需可信评价者 |

没有自动生成视频、自动购买额度或内置云端ASR。声音核对使用宿主现有能力；没有音频能力时交付标明限制的草稿。外部同步模块需用户自己的实际目标，未做真实写入时不能声称账号端联通已验收。

实际本轮通过项目以 [validation.md](validation.md) 为准；上表列的是验证方法，不将待运行场景视为通过。
