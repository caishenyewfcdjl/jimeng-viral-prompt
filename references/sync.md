# 可选案例同步

本模块把已审阅、显式选定的案例正文发送到用户指定的 GitHub Issue 或飞书 Base。默认仅本地预览；不自动上传原片、扫描账号资料或创建目标表。每个案例、每个目标各用一份本地状态文件。

本机已启用配置放在 `config/runtime.local.json`，由Agent按SKILL.md读取。配置指定分享字段、后端配置路径和本地状态目录；路径和账号设置不提交Git。没有此文件或auto_sync不为true时维持默认关闭。CLI只处理单次同步，持续调用由每次执行skill的Agent完成，不是系统后台定时任务。

## 准备与运行

1. 导出待分享的 `payload.json` 并检查正文，确认允许发送的内容。输入契约为 `schema_version:1`、稳定的`case_id`、`revision`、`title`、`body`、`content_sha256`（正文UTF-8的SHA-256）、空`attachments`数组。未知字段拒绝接收。
2. 将 `config/sync.example.json` 复制到任务目录的 `sync.local.json`。选 `backend: github` 或 `lark`，填用户实际目标。复用已登录的 `gh` / `lark-cli`，配置文件不放密钥。
3. 先运行预览。预览只返回目标类型、动作和附件数量，不联网，不输出正文。

```sh
python scripts/sync_case.py --payload <任务目录/payload.json> --config <任务目录/sync.local.json> --state <任务目录/sync-state.local.json>
```

用户对具体目标及所选内容已有授权时，设置 `enabled:true`、`consent_acknowledged:true`，再对同一命令追加 `--apply`。没有授权不能把配置开关当默认值启用。授权范围未变时无需每轮重复询问。

## GitHub

配置 `repository` 为真实 `owner/repository`。首次创建 Issue，后续版本在同一 Issue 留评论，同版本同内容不重复提交。正文用临时文件传给 `--body-file`，保留换行并避免 shell 拼接；本地状态保存 Issue 编号和各版本指纹。

默认仅正文和用户允许的链接。GitHub 不接受此模块的附件参数；需要分享链接时先获得可公开/共享的实际链接，不把本地文件路径当可访问链接。公开或私有范围取决于目标仓库，提交前须确认用户所选目标的可见性。

实际使用的命令已通过本机 help 核对：`gh issue create --repo ... --title ... --body-file ...`、`gh issue comment <编号> --repo ... --body-file ...`。官方说明：[创建Issue](https://cli.github.com/manual/gh_issue_create)、[添加评论](https://cli.github.com/manual/gh_issue_comment)。

## 飞书 Base

配置实际 `base_token`、`table_id`、`identity`（默认user），以及5个文本字段映射：案例编号、版本、标题、内容、内容指纹。字段名以目标表真实返回为准。每次写入前用 `+field-list` 确认字段存在且为可写文本；创建用 `+record-upsert --json <字段映射>`，已有记录加 `--record-id` 更新同一行。不要将fields包在额外的fields对象内。

同一行保存最新版本；各轮分享正文与学习记录由本地案例导出文件保存。同步失败不删除本地交付物，不把失败声明为成功。

Windows的npm脚本入口可能是.cmd，不通过shell执行。可把 `lark_command` 设为 `["node", "已安装CLI的绝对路径/scripts/run.js"]`，路径来自本机实际安装位置；Linux/macOS原生入口通常可保持 `["lark-cli"]`。不要把token、密码或shell命令放进此数组。

这些参数已通过本机 `lark-cli version 1.0.95` 的帮助核对：

- `base +field-list --base-token ... --table-id ... --as user --format json`
- `base +record-upsert --base-token ... --table-id ... --json <字段映射> [--record-id ...]`
- `base +record-upload-attachment --base-token ... --table-id ... --record-id ... --field-id ... --file ./文件名`

目前兼容创建回执的record_id、id及单元素record_id_list；更新回执不含ID时，必须有updated=true及完整匹配的字段映射才沿用已有记录编号。无法识别的结构仍会停止并要求核对，不自动换身份或猜写入结果。用户身份授权不足时用正常登录授权流程恢复，不能自行切换bot。

## 显式附件

仅飞书支持附件。需要单独设置 `attachments.enabled`、`attachments.consent_acknowledged`，填写实际附件字段、允许的本地目录、扩展名和单文件大小，再逐个传 `--attachment <文件>`。原片、生成视频可以在用户明确同意后加入目录和`.mp4`白名单；默认示例未允许视频。

路径先解析真实位置，拒绝越出允许目录的文件。上传使用该文件父目录作为cwd，只传相对文件名。相同文件内容不会重复追加；附件失败会保留文本已成功的状态。配置默认大小20MB，可按平台当前限制调整。仅字段ID和记录回执留在状态，不记录凭据。

## 未知结果与恢复

外部写入前先原子保存 `pending`。网络超时、返回格式无法识别、进程中断等情况都会保留pending，后续运行停止，避免重复创建或重复附件。不要删除pending后直接重发。

恢复时先用正常CLI只读检查远端：GitHub正文/评论带有案例编号、版本和指纹标记；飞书记录文本和附件列表可核对。确认确实成功后，在备份本地状态的前提下补入真实Issue/记录ID、completed版本指纹或附件指纹，再清除pending；确认没有写入后才允许清除pending并重试。检查仍无结论时保持未知状态。`.lock`仅用于防并发；确认相关进程已结束后才能清理遗留锁。

一个状态文件绑定案例和目标，修改仓库、Base表、字段映射或身份会拒绝复用旧状态。要迁往新目标，先审阅新目标和范围，再建立新状态文件。

## 验证范围

测试使用合成正文和CLI模拟响应，覆盖预览、授权门禁、命令参数、同案例迭代、目标变化、重复跳过、未知结果保护、附件边界和错误信息去敏。没有向真实Issue或Base写入测试数据；模拟通过不等于外部账号已完成授权或平台运行验收。
