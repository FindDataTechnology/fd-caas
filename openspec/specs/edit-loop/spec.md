# edit-loop Specification

## Purpose
剪辑环的确定性核心：词级逐字稿 → EDL JSON（剪辑决定表，cut 区间带 reason）→ ffmpeg 按 keep 区间
出片 → 逐切点 `checks` 自检与成片时长核对。素材剪辑走 EDL + ffmpeg；动效/包装/字幕动效仍走 HyperFrames。

## Requirements

### Requirement: 逐字稿到 EDL 的规划

`edit_plan(transcript, *, target_duration=None, fillers=None, min_silence=0.6, source=None)` MUST 把词级逐字稿
（`words[{text,start,end}]` + `duration`）转成 EDL JSON。口癖词（默认 `嗯/呃/啊/额`）与 `≥0.6s`
的静音间隙 MUST 切成 `keep=false` 且带 `reason`（`filler:<词>` / `silence`）的区间；其余为
`keep=true`（首段 `hook`，其余 `speech`）。`cuts` MUST 首尾相接、不重叠地覆盖 `[0, duration]`；
EDL MUST 含 `version=1`、`source`、`captions`、`grade`、`audio.fade_ms=30`、`checks`。

#### Scenario: 口癖与静音切成删除区间

- **WHEN** 对含 0.8s 头静音、一个 `嗯`（0.3s）、1.0s 中间静音、1.1s 尾静音的 6.0s 逐字稿调 `edit_plan`
- **THEN** `cuts` 从 0.0 连续覆盖到 6.0；删除段 reason 含 `silence` 与 `filler:嗯`；
  首条 keep 段 reason 为 `hook`，`kept_duration` 为 2.8（±0.001）

#### Scenario: target_duration 截断保留总长

- **WHEN** 上述逐字稿再传 `target_duration=2.0`
- **THEN** `kept_duration` 为 2.0（±0.001），超出部分的 keep 段改为 `keep=false` 且 reason 为 `over_target`

### Requirement: 字幕段与 SRT 时间轴映射

`edit_plan` MUST 只为完全落在 keep 区间内的词生成 `captions`（源时间轴 `{start,end,text}`），每条
MUST ≤16 字且 MUST NOT 跨越删除边界。`to_srt(edl)` MUST 用 `map_time_to_output` 把 captions 的
源时间映射到成片时间轴并输出合法 SRT（`HH:MM:SS,mmm --> HH:MM:SS,mmm`）。

#### Scenario: 字幕不跨删除边界

- **WHEN** 逐字稿中间有一段 1.0s 静音被删，静音前后的词都在保留区间
- **THEN** `captions` 不包含被删段里的任何词，且没有一条字幕的 `[start,end]` 跨过被删段

#### Scenario: SRT 时间轴减去被删时长

- **WHEN** cuts 为 keep `[0,2]`、delete `[2,3]`、keep `[3,5]`，caption 源时间 `3.0→4.0`
- **THEN** `to_srt` 输出该条为 `00:00:02,000 --> 00:00:03,000`

### Requirement: EDL 校验与失败语义

`validate_edl(edl)` MUST 返回错误码列表（空列表 = 合法）：`not_object`、`unsupported_version`、
`cuts_empty`、`cut_invalid`（非数值 / `end<=start` / `start<0`）、`cuts_overlap`、`no_keep_cut`、
`cut_out_of_source`。`edit_render` 对非法 EDL MUST 返回 `{ok:false, error:"invalid_edl", details}`
且 MUST NOT 写输出文件；`grade.lut` 或 `audio.bgm` 非空 MUST 返回 `{ok:false, error:"unsupported_feature",
feature}`；源文件缺失 MUST 返回 `source_missing`。

#### Scenario: 非法 EDL 被拒

- **WHEN** 传入 `version=2` 或没有 keep 段或区间重叠的 EDL 调 `edit_render`
- **THEN** 返回 `ok=false`、`error="invalid_edl"`，`details` 含对应错误码（如 `no_keep_cut`），无输出文件

#### Scenario: 未实现特性不静默忽略

- **WHEN** EDL 的 `grade.lut` 为非空字符串（或 `audio.bgm` 非空）时调 `edit_render`
- **THEN** 返回 `ok=false`、`error="unsupported_feature"`、`feature="grade"`（或 `"bgm"`），不出片

### Requirement: edit_render 按 EDL 出片与逐切点自检

`edit_render(edl, source_path=None, out_path=None)` MUST 用 ffmpeg 对每个 keep 区间 `trim` 后 `concat`
（有音轨时每段音频 30ms 淡入淡出；无音轨走 `-an`）输出 mp4，并用 ffprobe 量成片时长。成功后
`checks` MUST 含：每个 keep 段末尾一条 `{at, kind:"cut-boundary", ok:true}`，以及一条
`{at, kind:"duration-match", ok, delta, expected}`；`|成片时长 − 保留区间总长| > 0.2s` 时
`duration-match.ok=false` 且整体 `ok=false`。`edl` 传文件路径时 MUST 把 `checks` 回写该 EDL 文件；
captions 非空时 MUST 写同目录 sidecar `.srt`。

#### Scenario: 按 EDL 出片并通过时长自检

- **WHEN** 对 6.0s 测试源按 `kept=2.8s` 的 EDL 调 `edit_render`
- **THEN** 返回 `ok=true`，`|output_duration − 2.8| ≤ 0.2`，cut-boundary checks 条数等于 keep 段数且全 `ok=true`，
  `duration-match.ok=true`，`srt_path` 存在

### Requirement: edit_render 可复现

同一 EDL 与同一源文件重复调 `edit_render` MUST 得到一致的时长（两次 `output_duration` 差 ≤0.05s）
与一致的逐切点 `checks.at` 列表。

#### Scenario: 同一 EDL 渲染两次结果一致

- **WHEN** 用同一 EDL 对同一源文件渲染两次到不同输出路径
- **THEN** 两次 `output_duration` 差 ≤0.05s，两次 `cut-boundary` 的 `at` 列表逐项相等
