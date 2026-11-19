# 本地案例导出

使用 `scripts/export_case.py` 保存可追溯版本与学习卡。原片、产品图、生成视频留在本地；导出工具只写文本，不复制媒体，不发网络请求。

## 输入

```json
{
  "case_id": "demo-01",
  "revision": "v002",
  "title": "商品展示镜头的连续性",
  "target_model": "用户指定的模型",
  "category": "商品短视频",
  "prompt": "本轮实际使用的完整提示词",
  "outcome": "improved",
  "generated_evidence": "本地已审阅生成片的路径或证据索引",
  "feedback": "用户对本轮结果的原话",
  "observations": [
    {"shot": "s2 / 4.0-6.0s", "observed": "瓶盖在两次切镜之间保持闭合", "evidence": "对比帧索引", "hypothesis": "可能与明确闭合状态有关"}
  ],
  "learning": [
    {"type": "candidate_rule", "rule": "产品状态跨切镜时需要注明是否改变", "evidence": "本轮对应帧", "limitations": "单次生成，尚未隔离随机性"}
  ],
  "authorized_links": []
}
```

`case_id` 与 `revision` 使用小写字母、数字、短横线或下划线，以字母或数字开头，最长80字符。case_id跨轮次保持不变；提示词或观察变化时增加revision。

`outcome` 可为 `not_generated / generated_unreviewed / reviewed_partial / failed / mixed / improved / accepted`。除not_generated外都必须提供生成证据和观察；generated_unreviewed表示收到但未评价，reviewed_partial表示部分维度已核对而仍有未知项，两者都不是成功。证据字段不是自动验收，Agent仍须实际读取。learning.type 可为 `prompt_change / candidate_rule / reference_update / regression_case / tooling`，每条必须带依据和适用局限。

`accepted` 仅用于用户明确接受，或用户事先授权的验收标准已满足。必须补充 `acceptance` 对象：`basis` 为 `user_confirmed` 或 `authorized_criteria`，`evidence` 为相应原话/标准与通过证据。结构校验通过不等于用户接受。

发现先前学习结论错误时，新增learning条目`type: withdrawal`，使用与原候选完全相同的rule文本，写出撤回依据与局限；不覆盖旧版本。普通的learning空数组只表示本版本没有新学习，不隐式撤销历史候选。

其他字段如原片路径、产品资料、原始转录可存入本地case.json，但不属于分享字段。自动学习还可由用户选择共享outcome、skill_version、generation_parameters；未选就不会上传。文件中不要保存账号密钥。

## 命令

```sh
python scripts/export_case.py --input /path/to/case.json --output /path/to/cases
python scripts/export_case.py --input /path/to/case.json --output /path/to/cases --share-field prompt --share-field feedback --share-field learning
```

第一条仅生成匿名案例编号正文；第二条明确选中待分享的字段。分享文件生成后仍未上传。已存在的case_id/revision会拒绝覆盖，修改输入后需新revision。

输出包含完整本地case.json、learning.md、share-payload.json和带哈希的manifest.json。外部同步只读取share-payload.json，不读取完整案例。允许分享的字段是title/category/target_model/prompt/feedback/observations/learning/authorized_links。选中observations或learning时，先把其中的本地证据路径换成不含个人信息的证据索引。

工具拒绝常见凭据格式和本地绝对路径。这是额外检查，不是自动脱敏保证；分享前仍需审查选中的文字和链接。外部同步方式见 [sync.md](sync.md)。
