# 分段成片复核和接续取帧

拿到每段成片后，用这一段的 [提示词计划](prompt-contract.md) 做本地复核。计划、成片和接点都按本段第一帧为 0 秒。需要 FFmpeg、ffprobe 和 Pillow。整个检查不调用模型，不上传素材，不改原视频。

```sh
python scripts/segment_review.py --video take.mp4 --plan plan.json --output review-v1
```

默认取到视频末尾。如果只保留一段成片的前 5 秒，改用下面的命令。每次使用新目录，避免覆盖旧证据。

```sh
python scripts/segment_review.py --video take.mp4 --plan plan.json --join-at 5 --output review-at-5
```

连续检查两段时，在后一段加上前一段的报告路径。需要读取同目录中的接续图和试听文件，保留原目录结构。

```sh
python scripts/segment_review.py --video next.mp4 --plan next-plan.json --previous-review review-at-5/review.json --output review-next
```

`join.jpg` 并排显示前段接点前的有效帧和本段首帧。对照双手、站位、产品朝向和相机运动。两侧都有音轨时生成 `join.wav`，按顺序接起接点前、本段开头各至多两秒的声音，不做淡化或调音。用它查声线、重字和突兀停顿。`head.wav` 与 `tail.wav` 是本段两个短试听样本，仅用于本地复核。缺少一侧声音时报告待核。

## 先看 review.md，再决定接点

1. 核对实际时长和黑场。工具按解码帧的显示时间取证，把至少 98% 像素亮度低于 32 的帧标记为疑似黑帧。暗景可能误报。查看黑场覆盖的计划台词，听清原声有无提前结束、拖尾或截字。
2. 核对接续帧。工具只在接点之前找最后一张有效画面。如果接点前紧邻一段黑场，就把候选剪切位置退到该黑场起点。保留到候选剪切位置之前，续拍以原尺寸 `handoff.png` 锁定机位、左右站位、表情、手指、产品朝向与开封状态。写清正在延续的动作、运镜方向及下一次开口的时间和台词。拼接时检查接缝，去掉重复的静帧或手势。
3. 逐个查看计划外变化的相邻两帧。在连续推镜中留意人物突然远离、构图跳动或动作重放。光照骤变也会触发候选，缓慢变化可能漏检。可用 `--scene-threshold` 调整场景变化灵敏度，默认 0.18。每个计划切点最多匹配一次，默认容差 `--cut-tolerance 0.12` 秒。
4. 对照原声逐句播放。每个画内台词区间抽取最多 6 张带时点的画面，短区间保留全部可用帧。先核首字开口和尾字收口，再核唇形、下颌、重音动作、听者是否误开口。跨镜区间只核该镜说出的部分。若计划没有分镜台词，报告用“整句参考”提示上下文。再听画内转画外时有无换人、换音色、重说或漏词。

## 给后续工具的 review.json

- `source_sha256`、`plan_sha256` 绑定本次视频和计划。`timing` 记录第一帧源时间，`duration` 为画面时长。音轨是否存在见 `audio_present`。
- `handoff.requested` 为原请求，`handoff.cut_at` 为避开黑帧的候选剪切位置，`handoff.frame.time` 为所取帧的本段时间。`source_pts_time` 是源媒体时间，`source_frame_index` 从 0 开始。接点前全黑时 `frame` 为 `null`，不会写出接续图。改选接点或返修成片。
- `handoff.crossing_lines` 标记候选接点切入的计划台词。`black_ranges[].line_ids` 标记与黑场重叠的台词。出现重叠时听原声，另选完整句界或补齐画面后重查。
- `candidate_cuts`、`unexpected_cuts`、`missing_cuts` 分别为检测候选、未匹配候选、未匹配的计划切点。`cut_pairs` 与 `lip_windows` 提供相邻帧和画内口型抽帧的索引及图表文件名。
- `pending_visual_and_audio_review` 表示仍需人工看画面、听原声。工具不会判定角色、声线、嘴型、产品或动作已经一致，也不会自动裁片。证据目录含成片画面和对白，留在本地任务目录。
