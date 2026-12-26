# 更新记录

[返回项目首页](README.md) · [GitHub 正式版](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/releases)

按主分支合并日期（UTC）整理。此前的记录按功能归档，日期代表合并时间。

## v2026.12.26 · 原片复核与自动纠错

- **先复查，再提问。** Agent 写完初稿后独立回看原片、复听原声，找出漏写、多写、说话人错误和动作时点偏差。先在本地提取疑点前后的画面和短音频，仍影响还原时才集中询问。[复核流程 #50](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/50)
- **保留容易漏掉的细节。** 逐次核对手指接触与现场声、画外取物、背景与前景、窗光投影、反射和面部明暗。每段按 4000 字检查，超长先缩减末尾通用防错规则。指定 15 秒时，符合条件的 16–17 秒素材可同步调整画面和对白时点。[镜头细节 #49](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/49)
- **修订后再验。** 核对音视频来源、用户确认的内容和分段设定。减少敲击、声音、镜头或台词要有回查依据。拦截冲突的字幕指令，已审方案修改后先保留待复核稿，复核后再导出。[对抗测试与修复 #51](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/51)

升级时保留本机配置，更新完整技能目录并重新加载。已生成的旧提示词不会自动改写。实际成片的口型、手部和字幕仍需看画面核验。

## 2026-12-24 · 按原片核对景别与运镜

对照镜头开始、中间和结束的画面，记录取景边界、人物占比、背景相对移动与焦点。区分主体移动和相机运动，把动作、说话人和时间对应起来。[#48](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/48)

## 2026-12-13 · 长视频离线交付

超过 30 秒按原片节奏和可用切点分组，避开未说完的句子。解压后打开「打开我.html」，逐段查看参考图、上传顺序和接画提示，一键复制提示词。[#47](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/47)

## 2026-12-12 · 同镜续拍与接缝检查

每段独立写清人物、商品、声线和首末状态。连续推镜保留运动方向，生成后可对照接缝前后的画面与声音，排查跳切和截字。[#45](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/45)

## 2026-11-24 · 精确时码与多种导出格式

按实际视频帧时间取证，补齐跨段交接、六种输出格式和限制轮次的局部迭代。可选后台复核支持连接检查与预算控制，需另行配置授权。[#33](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/33) · [#34](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/34) · [#35](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/35)

## 2026-11-22 · 逐镜证据与局部修订

新增交付文本检查、飞书需求归档、切镜分析、转录导入、运动测量和原片与成片对照。修改指定镜头时保留其他内容和历史版本。[#28](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/28) · [#29](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/29) · [#30](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/30)

## 2026-11-19 · 换品适配与成片复盘

依据产品图调整使用部位、朝向和接触面，保留原片其余细节。支持成片证据归档、复盘建议和已撤回建议的状态管理。[#6](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/6) · [#21](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/21) · [#23](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/pull/23)

## 2026-11-17 · 初始功能

支持本地拉片、逐镜拆解、按指定范围替换品牌和输出即梦提示词。案例保存在本地，可按授权配置同步。[首个提交](https://github.com/caishenyewfcdjl/jimeng-viral-prompt/commit/b2bd0073)
