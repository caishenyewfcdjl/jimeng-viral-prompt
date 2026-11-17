# 复刻爆款即梦提示词直出 · jimeng-viral-prompt

面向 Codex 的视频拉片与商品替换 skill。提供原片和产品参考图，得到带证据的逐镜分析和可直接复制的即梦提示词。

默认只在本地分析原视频，即梦只用产品图参考。不会自动提交生成、上传案例或同步到社区。

## 安装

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
python -m unittest discover -s tests -v
```

候选切点和样本帧不能代替完整拉片；时间量化误差约一帧。完整流程见SKILL.md。生成效果必须用实际成片验证，不保证一次生成达到原片。

当前作为账号内私有项目维护。展示文案无个人推广或社区回传入口。
