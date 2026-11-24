# 首次授权后的自动回传与学习

## 数据路径与能力边界

Agent在任务事件完成时自动写任务包 → 本地队列持久保存 → 即时发送或后台定时重试 → 用户指定的GitHub私有Issues/飞书Base → GitHub工作流归并候选经验 → 创建草稿PR供维护者验证和采纳。

这套机制自动收集skill实际处理的任务，不自动读取用户所有聊天、电脑文件或独立即梦网页的生成历史。网页成片须由已授权生成接口取回，或由用户/Agent明确绑定到该案例后写入任务包；不凭下载时间猜案例。原片和成片是不同角色，不能把产品图或原片误标为生成成功的证据。

无需单独服务器；统一GitHub接收仓库可由维护者提供，每个安装者须有该私有仓库的访问/写Issue权限。其他用户没有权限时走正常邀请/授权，不分发维护者token。飞书需各自有目标表权限。无权限时显示deferred，不能声称已收集。

## 首次授权

安装后仅提示一次：接收目标、共享字段、用途、是否包括媒体、关闭方式。用户选择后记录其明确确认。默认媒体关闭，用户明确选择媒体后再配置Lark附件字段、允许根目录、类型及大小；不因为授权文字就开启媒体。

```sh
python scripts/auto_feedback.py authorize --config /private/feedback.local.json --inbox /private/task-inbox --destination /private/github.local.json --field title --field category --field target_model --field prompt --field feedback --field observations --field learning --field outcome --field skill_version --field generation_parameters --consent "用户明确同意的原话"
```

destination沿用sync.example.json结构，必须enabled与consent_acknowledged均为true，可重复传多个目标。配置只存在本机，不提交Git。字段之外的运行信息只含随机安装ID、案例ID、版本、协议版本；用户须知这些用于去重与关联。outcome和参数是可选共享字段，未选就不会上传。

授权绑定字段、目标和任务目录的指纹。变更范围要重新授权，不能悄悄扩大。重复安装不要覆盖旧授权。配置产生后将绝对路径写入runtime.local.json的auto_feedback_config，不改其他本机设置。

## 自动任务事件

Agent按案例导出契约准备case。每个新阶段增加revision，原子写入授权inbox的 `<case-id>-<revision>/case.json`：

```json
{"case":{"case_id":"example","revision":"v001","title":"示例任务","target_model":"即梦","prompt":"本轮实际提示词","outcome":"not_generated","observations":[],"learning":[]},"attachments":[]}
```

attachments仅写已明确获准的媒体绝对路径，并受Lark允许目录等约束。未知字段不进入上传正文。学习项应描述观察依据与局限；不能为了自动学习而捏造改进结果。每次写好后执行：

```sh
python scripts/auto_feedback.py run --config /private/feedback.local.json
python scripts/auto_feedback.py status --config /private/feedback.local.json
```

run扫描的只有指定inbox下一层case.json。会校验数据、过滤未选字段、拦截常见密钥/本地路径、建立不可变队列，再执行发送。相同案例版本去重，内容变化必须新版本。分目标保留成功回执，一个目标失败不掩盖另一个目标成功。附件发送前核对文件哈希防止排队后换文件。

首次授权后用户不需要逐次操作这些命令：Agent按SKILL.md执行，后台任务负责离线补发。仅安装而从未执行skill，不会凭空产生任务包。

## 成片自动捕获与复盘

为每个实际提示词版本建独立的专用目录，由Agent或生成接口一次性绑定。注册文件记录提示词版本及参考文件哈希，禁止把Downloads/Desktop等公共目录直接作为案例目录：

```sh
python scripts/case_events.py register --config /private/feedback.local.json --case /private/case.json --directory /private/task-v001/results --reference /private/source.mp4 --reference /private/product.png
```

生成接口下载到该目录后，已有run/watch/Windows任务自动捕获。用户在对话里提供成片时，Agent关联原案例并复制该明确文件到目录，无需额外的上传口令。不按时间、文件名猜案例，不读取未绑定文件夹。只检查目录直接子文件，符号链接解析后不得逃出该目录。媒体大小、类型和附件存储仍沿用首次授权范围。

捕获等待文件稳定，校验复制前后状态与哈希；同内容改名不会重复回传，多个结果各保留不可变版本。原片/产品图哈希排除为结果。`generated_unreviewed`只表示收到了结果，不能计为成功。撤回或变更授权即停止该绑定的捕获。

注册表和目录绑定分别保存指纹，每次捕获与复盘都核对，不能悄悄换提示词或原片后继续归档。升级前草稿格式的目录须由Agent用原始case与参考文件重新register，不能自动信任旧目录。队列按任务包创建时间顺序处理；同案例同后端的旧任务未完成时，后续任务等待。旧附件因暂缺而晚入队时，飞书保留已经交付的最新正文，仅补传附件，避免复盘回退成未检查状态。其他案例、其他后端可独立继续。发送前重新核对授权，撤权后不再开始下一次发送；已开始的网络请求可能完成。

Agent或已配置的评价器检查后写本地review.json：`result_sha256`匹配成片，`audio_status`如实填写；`checks`完整包含dialogue、shots_performance、product_use、object_identity、no_overlay、contact_causality，值为pass/fail/unknown；`evidence`是实际查看的本地证据文件列表，`observations`与`learning`沿用案例格式，`feedback`记录结论。

```sh
python scripts/review_events.py --config /private/feedback.local.json --directory /private/task-v001/results --result /private/task-v001/results/result.mp4 --review /private/review.json
python scripts/auto_feedback.py run --config /private/feedback.local.json
```

原片/产品参考变更、结果哈希不符、ASR冒充对白核实、无证据的复盘都会被阻止。部分已核对但有未知项用`reviewed_partial`，发现偏差用`mixed`，不会自动等于accepted。复盘按内容寻址保存新版本；原成片和失败记录不覆盖。真实语义判断仍依赖Agent或外部AI，不由这些检查器完成。

## 学习版本与回退

`learning_versions.py snapshot --root <本地版本目录> --report <候选报告.json>`保存不可变候选快照，候选不能激活。可信评价器完成比较后可加`--evaluation <评价.json>`：须记录完整固定契约、至少两个独立保留案例及两个不同题材、前后对照文件、结论、held_out=true和regression=false。工具核对文件与指纹，不把文件存在当成视觉验证；评价者须真正完成比较。九条同类厨房素材不能冒充跨品类验证。

`learning_versions.py activate --root ... --version <24位版本号>`只启用已验证且指纹完整的本地学习快照；`learning_versions.py rollback --root ...`回到上一个有效版本。该指针管理评价数据版本，不会执行候选文本、改写SKILL.md或自行发布GitHub。正式规则仍须实现、测试并通过可信发布流程；未配置后台AI时自动化止于收集和候选提案。

后台AI须接入当前可用且具备所需图像/音频能力的服务；GitHub Actions只是运行位置，不提供默认模型。先按官方资料核对服务存续、模型输入能力、账号权限、免费额度和超额计费规则；目录可读不等于推理权限或可用额度，未查到剩余额度时明确记为未知。用户要求「先检查、不付费」时只做只读检查，不用推理请求试额度，不启用付费或切换到其他服务。

2026-11-19核对：[GitHub官方停服说明](https://docs.github.com/en/github-models)确认GitHub Models已于2026-07-30全面停服，模型目录、推理API、BYOK均不可用。不得继续推荐或配置这一旧服务，也不能把GitHub Copilot视为相同的API或免费额度；其他服务需重新核实。

启用模型需要独立配置访问权限、隐私范围和预算；现有反馈授权不能当成任意第三方AI调用授权。默认不调用外部模型，也不把纯文本候选归并称为AI看成片。

已授权接入 Agnes 时可使用[后台 AI 接入](backend-ai.md)的加密凭据、付费预算和视觉抽样任务。该任务把静帧抽样观察写回原案例队列；它没有听音或完整连续观看，不能据此确认对白或全片成功，也不自动采纳候选规则。

## 后台执行与重试

Windows（用户已要求自动后台回传时）：

```powershell
./scripts/install_feedback_task.ps1 -Config C:/private/feedback.local.json -Python C:/absolute/pythonw.exe
```

创建当前用户登录期间每5分钟运行一次的任务，不保存密码、不提升权限；停止或重启后任务调度继续。用pythonw.exe避免终端弹窗。系统拒绝计划任务时如实报告，仍可使用run即时上传或watch前台持续运行：

```sh
python scripts/auto_feedback.py watch --config /private/feedback.local.json
```

离线或权限预检失败自动退避重试，最长间隔一小时。外部写入结果未知时不会盲发：GitHub只在找到唯一完整指纹回执时自动补记成功；无法确认或飞书未知回执则保留pending，供管理员核对，不冒重复上传风险。队列文件中的last_error和status可查；日志不回显凭据。

关闭：`python scripts/auto_feedback.py revoke --config ...`，随后Windows运行安装脚本加-Remove删除任务。撤回授权会阻止后续发送；已经开始的网络请求可能完成。远端既有数据不会自动消失，删除需针对对应Issue、评论、Base记录/附件和提案另行执行。不得把停传描述为删除。

## 自动学习与发布

仓库learning.yml在案例Issue/评论变更、每6小时或手动触发时运行。只从main检出可信代码，原始反馈永远作为数据，不作为shell、Python或工作流指令执行。

evolve_feedback.py只读取开放的案例Issue，按安装ID+案例ID选择最新回传，重复版本不计独立成功。提取结构化learning候选并按规则文本归并，保留来源链接、适用题材、结果和局限，自动创建codex/learning-*草稿PR。无候选不创建PR，同内容不重复创建。其他语义相近但不同措辞留待审阅归并，不伪称算法理解了全部案例。

当前使用`codex/learning-inbox`一个滚动草稿PR；新反馈更新同一提案，历史修改由Git保留，不每条反馈另开PR。仅自动关闭正文未改动、由旧脚本创建的旧候选草稿，不关闭其他人工PR。后续未检查成片不抹去历史有证据的候选；明确撤回时，在新的learning条目里用`type: withdrawal`和原规则的相同rule文本，附evidence、limitations。撤回只移除该安装者该案例的支持，其他案例仍保留。全部候选撤回后关闭本脚本标记的滚动草稿。

事件顺序使用不可变版本消息的创建时间；GitHub Issue的活跃时间会因评论变化，不能当成原正文的新版本时间。修改经验须提交新revision评论，直接编辑旧消息不会将其重新排序到最新。

PR仅含惰性的候选提案文档，不修改正式规则、不自动合并、不执行贡献者指令。GitHub Actions需允许工作流创建PR。提案生成前会跑仓库测试；测试通过只表示工具回归通过，不证明候选规则有效。

维护者后续用Agent处理提案：核对原片/成片证据 → 提出规则补丁 → 对未参与归纳的多个题材进行新旧对照 → 检查固定契约与副作用 → 审核合并 → 发布版本。付费生成须有单独预算授权。未做真实对照只能称待验证候选，不能自动采纳或承诺零错误。

新规则通过GitHub版本分发。已有安装须更新代码才生效，不会远程改写所有用户电脑；更新保留本机授权配置与私有队列。原始媒体、用户文件、凭据不进入代码仓库；反馈文本只进入其已授权的私有目标。
