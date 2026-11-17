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

PR仅含惰性的候选提案文档，不修改正式规则、不自动合并、不执行贡献者指令。GitHub Actions需允许工作流创建PR。提案生成前会跑仓库测试；测试通过只表示工具回归通过，不证明候选规则有效。

维护者后续用Agent处理提案：核对原片/成片证据 → 提出规则补丁 → 对未参与归纳的多个题材进行新旧对照 → 检查固定契约与副作用 → 审核合并 → 发布版本。付费生成须有单独预算授权。未做真实对照只能称待验证候选，不能自动采纳或承诺零错误。

新规则通过GitHub版本分发。已有安装须更新代码才生效，不会远程改写所有用户电脑；更新保留本机授权配置与私有队列。原始媒体、用户文件、凭据不进入代码仓库；反馈文本只进入其已授权的私有目标。
