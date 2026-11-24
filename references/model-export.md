# 从同一份事实导出不同模型提示词

只在用户指定目标模型时切换；默认仍是中文即梦。`model_export.py` 接收已核对的 `prompt_contract` 计划，保留每条镜头描述、原句、角色、时点和画内/画外关系，只调整提示词组织与实际素材引用的写法，不翻译对白。

```sh
python scripts/model_export.py --plan 任务/plan.json --target kling --output 任务/kling-v001 --reference-mode text_only
```

支持 jimeng/generic/veo/sora/kling/wan：即梦保持既有交付文本；Veo 分开画面、摄影与声音；Sora 保留时间顺序的场景段落；Kling 列独立镜头与镜头时长；Wan 先列动作/镜头，再列稳定背景。它们是可复制的提示词格式，**不是已接通的生成 API**，不会生成模型参数、调用模型或上传素材。

## 当前版本能力与素材

不在代码里写死模型时长、声音、负面字段或可用状态。需要按平台限制检查时，用 `--profile 本地能力.json` 传入已核对的具体版本：

```json
{
  "schema_version": 1,
  "target": "kling",
  "model_version": "填写当前实际使用的完整版本",
  "source_url": "https://kling.ai/quickstart/klingai-video-3-model-user-guide",
  "checked_on": "2026-11-23",
  "max_duration_seconds": 15,
  "supports_audio": true,
  "negative_prompt": "inline",
  "available": true
}
```

示例仅展示字段；使用前核对具体界面/端点。脚本只检查这份声明，不证明网页内容和能力已由它独立验证。没有能力文件仍能出草稿，缺口明列；明确超出时长就拒绝，交给分段工具，不自动压缩。声明不可用时保留草稿并提示，不擅自更换模型。无原生声音能力时，台词完整保存于 `audio.md/package.json`，画面提示词交接后期音轨，不让不支持声音的模型执行空指令。

有参考素材时用 `--assets 实际素材.json`。这是按真实上传顺序登记的数组，例如 `[{"kind":"image","slot":1,"role":"product","token":"@Image 1"}]`。只有 setup/visual/camera 的素材标记转换；对白中的相同字符仍原字保留。禁止把 image 变成 video 或改成另一个槽位。产品图模式只允许 product image，text_only 不允许任何素材；需要多模态时显式指定 `--reference-mode multimodal`。素材表不等于已上传回执。

输出 prompt.md、完整时间轴 package.json、声音交接 audio.md、指纹 manifest.json；明确声明单独负面输入时额外给 negative.md，不将实物印刷列入禁用。源计划和旧输出不覆盖。不同格式没有新增事实，仍须复核提示词语义与实际生成结果。

## 本轮核对的官方资料

- [Google 视频文档](https://ai.google.dev/gemini-api/docs/video)：2026-11-23 读取时已区分停用的 Gemini API Veo Preview 与其他服务端点，不能把历史 Veo 示例当当前所有端点可用。
- [Kling VIDEO 3.0 指南](https://kling.ai/quickstart/klingai-video-3-model-user-guide)：支持逐镜表达与声音描述，实际能力依所选版本/入口核实。
- [Wan 官方推理入口](https://github.com/Wan-Video/Wan2.2/blob/main/generate.py)：声音与推理参数随任务类型变化，不用统一自然语言格式冒充 API 请求。

这些资料用于核对格式边界，未复制其提示词模板。Sora 等入口同样由当前能力记录约束；未核对版本时不给可执行参数或在线可用承诺。
