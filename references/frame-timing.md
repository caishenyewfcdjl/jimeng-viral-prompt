# 请求时间与真实帧时间

新版 `analyze_video.py` 保留原参数、候选切点、前三秒密帧、音轨和联系表。旧清单不回写。对新证据，`frames[].time` 改为**实际解码帧相对首张视频帧的呈现时间**；原抽帧请求单独记录在 `requested_time`，两者差值为 `request_delta_seconds`。例如 10 fps 的素材请求 0.25 秒，可能选到真实 0.20 秒，不再把图片标成 0.25 秒。

实现依据 [FFprobe 官方 show_frames/show_entries](https://ffmpeg.org/ffprobe.html#Main-options)、[FFmpeg 官方 select/showinfo](https://www.ffmpeg.org/ffmpeg-filters.html)。先流式读取一次视频帧时间索引，再按最近真实时间选帧；等距时选较早帧。之后 FFmpeg 按解码呈现顺序的帧序号一次抽取，用 `-copyts` 和 `showinfo` 交叉验证每张输出的 PTS。不再对每个请求分别启动一次 seek/抽帧，不缓存整条视频的像素。

每条帧记录包含：

- `time`、精确有理数 `time_fraction`、`requested_time`、请求偏差。
- `source_frame_index`：从零开始的解码呈现顺序序号，不是编码包序号。
- 源 `pts`、`best_effort_timestamp`、实际使用的 `decoded_pts`、`time_base`、未归零的 `source_pts_time`。
- `timestamp_source` 与 `timestamp_is_approximate`。缺原 PTS、仅有解码器 best-effort 时仍明确标近似；没有可用解码时间戳就失败，不拿请求时间冒充实际时间。
- JPEG 文件 `sha256` 及抽取阶段的 `extraction_pts`、`extraction_time_base`。若抽取 PTS 与索引不一致，任务失败，不宣称证据已绑定。

`timing.origin_pts/origin_seconds` 保存首帧源偏移。所有 `time`、候选切点和 `duration` 使用同一条首帧归零时间轴；FFmpeg 候选切点检测先做 `setpts=PTS-STARTPTS`。源 PTS 2 秒开始的一秒视频仍是局部 0—1 秒，不把容器结尾的 3 秒当片长。

有最后一帧真实 duration 时，按其 PTS 与 duration 计算可见范围末端。缺最后一帧 duration 时只可使用足以覆盖末帧的 stream duration，`visual_end_seconds=null`，说明片尾显示时长未确定；不从平均帧率虚构。连这一依据也没有则明确失败，保留需要核实的缺口。无论平均帧率尾帧调度如何，实际最后一张可解码帧都单独纳入选帧。

多个请求可能命中同一帧，各请求均保留，指向相同图片及指纹。这些重复不是新增运动证据。联系表同时标实际时间与请求时间。已有 `paired_review.py`、`motion_probe.py` 可继续读取 `time`；比较旧证据时仍遵守旧清单的近似标记。

`--max-decoded-frames` 默认 100000，上限 1000000，限制流式读取的时间索引；超过就终止子进程，不先收集整份 JSON 再报错。还有按视频长度设置的索引超时。`--max-frames` 仍限制请求/证据条目数；增加实际尾帧导致超限时明确报错，不静默删帧。按 FFmpeg 9 的文件参数语法和较旧版本的 filter script 加载选择表达式，避免长表达式触发 Windows 命令行长度上限。

这提高的是文件内时间与图片的对应准确性，不证明镜头、口型或动作已经审阅。容器时间戳本身错误、不可解码、倒退或时间基缺失时需要检查源文件；工具不会修复源素材来制造精确结果。音轨仍按原流程提取；可读音轨起点与视频首帧的差值另记 `audio_timeline_offset_seconds`，未知则为 null，不宣称自动听音或音画对齐已验证。
