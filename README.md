# 复刻爆款即梦提示词直出 · jimeng-viral-prompt

面向 Codex 的通用视频反推 skill，适用于所有视频题材，不限某个产品或清洁场景。提供原片（商品替换任务再附产品图），得到带证据的逐镜细节分析和可直接复制的即梦提示词。也支持帧序列、分镜及用户指定的其他视频模型。

默认只在本地分析原视频，即梦只用产品图参考。不会自动提交生成；案例导出保存在本地。可选同步需由用户配置自己的GitHub/飞书目标并明确启用。

## 一键安装（复制给 Codex）

将下面整段复制给 Codex，即可让它完成安装、依赖检查和可用性验证：

```text
帮我安装「复刻爆款即梦提示词直出」skill：
https://github.com/caishenyewfcdjl/jimeng-viral-prompt

安装到 ~/.codex/skills/jimeng-viral-prompt，自动安装所需依赖，检查 Python 和 FFmpeg，完成后验证是否可用。若已安装，请保留本机同步配置并更新到最新版。
```

仓库目前为私有仓库，安装者需登录已获得仓库访问权限的 GitHub 账号。飞书/GitHub 同步配置只保存在各自本机，新设备安装后需要单独配置。

## v2 能力

默认严格复刻：**爆款原文案只更换指定品牌名称，剧情、运镜、景别、时点、动作、表情神态不修改、不润色；疑似违规词不自动替换。生成画面严禁字幕、标题和其他叠加文案，仅保留实物包装原有标签。** 换品时先核对上传产品图的明确用途；若使用部位或出液结构不同，仅调整该部位与必要的朝向、接触、展示面，其他任何地方不改。真正受限的内容明确说明，不暗中改稿。

多镜头使用逐镜状态和作用域检查，防止后段姿态、成品状态、工具或动作污染前段。文案和镜头台账可运行 `python scripts/check_fidelity.py <fidelity.json>` 校验。规则与格式见[严格复刻与镜头状态隔离](references/strict-replication.md)及[换品用途最小适配](references/product-substitution.md)。这能发现已记录的差异，不能保证生成模型零错误；还需对照原片和成片复核。

逐镜细节覆盖构图、运镜、表演视线、轨迹、物体状态、场景背景、光色画质、剪辑与声音；已确认细节写进最终提示词，不仅保存在分析表。缺失证据明确标出，不靠猜测补全，也不把局部案例写成所有视频的剧情模板。

- 原有切镜候选、前三秒密集抽帧、带时间码联系表、音轨提取和审稿校验保留。
- 按素材选择手机随拍质感、职业与地区环境、工具接触、安装过程、材料状态、物理效果和反光控制。
- 声音按起点、声床、台词、动作瞬态、音乐与画面同步拆解；核实状态单独记录。
- 支持用户提示词范例的结构/长度/语言适配，以及图像、视频、音频参考模式切换。
- 生成失败和成功都可逐镜复盘，输出分级学习卡、不可覆盖的案例版本。
- 可选GitHub Issues和飞书多维表格同步。同一案例复用远程记录；默认预览，重复请求去重，提交结果不明时暂停重发。

具体覆盖与验证边界见 [能力清单](evals/capabilities.md)。

## 自动回传与学习

支持首次明确授权后自动回传：任务产生的提示词、反馈、修订与复盘由Agent写入专用目录，即时上传；Windows用户级任务每5分钟补发，或跨平台watch持续运行。包括持久队列、去重、退避重试、回执恢复、分目标状态和关闭开关。

GitHub后台自动把结构化经验归并为带证据的草稿PR，维护者验证后发布规则更新。默认不自动合并，不把测试通过当成生成质量已验证。媒体仅走单独授权的飞书附件通道。不同用户须各自授权且有接收目标权限，不共享账号凭据。

完整配置、自动事件、停传与验证边界见[自动反馈闭环](references/automatic-learning.md)。没有后台进程或计划任务时，仅在Agent运行时处理；独立即梦网页成片不会自动被读取。

## 命令行安装

```sh
git clone https://github.com/caishenyewfcdjl/jimeng-viral-prompt.git ~/.codex/skills/jimeng-viral-prompt
python -m pip install -r ~/.codex/skills/jimeng-viral-prompt/requirements.txt
```

还需在PATH中安装FFmpeg和ffprobe。Windows可将安装路径写成完整目录。私有仓库需要有访问权限的GitHub身份。

## 使用

提供原视频与产品图后说：

> 用复刻爆款即梦提示词直出一键拆解，保留原片关键镜头、节奏和表演，替换成这个产品，只用产品图参考，直接给我即梦提示词。

工具会生成候选切点、带时间码的抽帧和音轨，Agent继续进行视觉分析和声音核对。音频识别不内置云端服务；没有可用听音/转录能力时会明确交付草稿，不冒充音频已验证。

一次交付提示词、实质调整与必要不确定项；拉片表和证据保存在本地任务目录。用户的媒体、商品图片、转录和任务记录不放进仓库。

## 本地工具

```sh
python scripts/analyze_video.py --input /path/to/video.mp4 --output /path/to/task/evidence
python scripts/check_review.py /path/to/task/shots.json
python scripts/export_case.py --input /path/to/case.json --output /path/to/cases
python -m unittest discover -s tests -v
```

候选切点和样本帧不能代替完整拉片；时间量化误差约一帧。完整流程见SKILL.md。生成效果必须用实际成片验证，不保证一次生成达到原片。

本地案例格式见 [案例导出](references/case-export.md)，可选远端配置见 [同步说明](references/sync.md)。Python导出工具不依赖外部账号；同步模块另需正常授权的gh/lark-cli。

当前作为账号内私有项目维护。项目不含个人推广、预设社区接收地址、许可证文件或捆绑的第三方工具源代码。运行依赖单独安装。
