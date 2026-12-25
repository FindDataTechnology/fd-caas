---
lane: deep
stories: [us-cvl-edit-edl]
---

# Proposal: add-video-edit-loop

## Why

用户 2026-12-25 拍板的《视频解决方案深度优化方案》里，缺口 **G1（剪辑环缺失）** 是最大的一条：
CaaS 今天的「自动剪辑」只有模板渲染 / 手写 storyboard，没有「把一段长素材剪成 30s 竖屏」的
确定性剪辑面——全仓 grep 不到 `edl` / 逐字稿 / 切点自检。用户同时拍板 **D4 双轨**：
**素材剪辑走 EDL + ffmpeg**（确定性、便宜、可复现），动效/包装/字幕动效仍走 HyperFrames
（现有 storyboard/type 管线不动）。

借鉴 video-use（MIT，★32,741）的机制：**LLM 不「看」视频，读逐字稿 → 产出 EDL（剪辑决定表）
→ ffmpeg 逐切点执行 → 逐边界自检**；EDL 本体是可读、可审、可复现的 JSON 契约（方案 §5.1）。

本 change 是 decision_program 的第 5 个里程碑（M5）：把「逐字稿 → EDL → ffmpeg 出片 + 自检」
这条确定性链路落成本地工具 `edit_plan` / `edit_render`。

**非目标**（本 change 不做）：
- `edit_transcribe`（ASR）：蓝图故事 `us-cvl-edit-edl` 的 acceptance 输入已经是「一段逐字稿」；
  转写属于 P2（需选型 whisper / 云 ASR），不阻塞 M5。
- 调色 LUT / BGM 混音：EDL 里有 `grade.lut` 与 `audio.bgm` 字段，但 v0 的 `edit_render`
  遇到非空值 MUST 返回 `unsupported_feature`（不静默忽略）；实现在后续 change。
- 字幕**烧录**：v0 把 captions 写成同目录 sidecar `.srt`（时间轴已映射到成片时间轴），
  HyperFrames 包装 / 硬字幕仍走渲染面。
- 按拍剪（beat sync）、镜头卡库、剪映草稿导出（方案 §5.1 的 P2 部分）。
- 回复闸（M6 add-video-reply-gate）、审片闸、fleet cadence。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/edit.py`（纯函数 + ffmpeg 执行层）**：
   - 常量：`EDL_VERSION = 1`、`DEFAULT_FILLERS = ("嗯", "呃", "啊", "额")`、
     `DEFAULT_MIN_SILENCE = 0.6`、`DURATION_TOLERANCE = 0.2`、`FADE_MS = 30`、
     `CAPTION_MAX_CHARS = 16`。
   - 纯函数（不碰 ffmpeg，CI 必绿）：`normalize_transcript`、`detect_silences`、`detect_fillers`、
     `build_cuts`、`apply_target_duration`、`kept_duration`、`build_captions`、
     `map_time_to_output`、`to_srt`、`edit_plan`、`validate_edl`。
   - 执行层：`probe_duration`（ffprobe 量时长）、`render_edl`（按 keep 区间 ffmpeg
     trim + concat，每段音频 30ms 淡入淡出；成功后量成片时长并生成逐切点 `checks`，
     写 sidecar `.srt`）。
   - EDL JSON 契约（version=1）：`source` / `cuts[{start,end,reason,keep}]` /
     `captions[{start,end,text}]` / `grade{lut,strength}` / `audio{fade_ms,bgm}` / `checks`。
2. **本地 MCP 工具 +2（新文件 `mcp-server/mcp_server/tools/edit.py`）**：
   - `edit_plan(transcript, target_duration=None, fillers=None, min_silence=0.6, source_path=None, source_duration=None, out_path=None)`
     → `{ok, edl, edl_path, kept_duration, cut_count, caption_count}`。
   - `edit_render(edl, source_path=None, out_path=None)` → `{ok, output_path, output_duration,
     kept_duration, delta, checks, srt_path, edl_path}`；`edl` 传文件路径时，成功后把 `checks`
     回写进该 EDL 文件（EDL 自带自检记录）。
   - 2 个工具仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 42 → 44）。
3. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED`、`mcp-server/tool-surface.json`
   的 `content-loop` 组加 2 个工具、`tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（42 → 44）。
4. **测试**：
   - `tests/test_content_loop_edit.py`（纯函数层，无 ffmpeg 依赖）：切片 / 口癖 / 静音 / target 截断 /
     字幕不跨删除边界 / SRT 时间轴映射 / validate_edl 错误码 / render 的守卫（非法 EDL、
     unsupported grade/bgm、source_missing）。
   - `tests/test_content_loop_edit_render.py`（真 ffmpeg/ffprobe；`skipif` 缺二进制）：
     合成 3s 测试源 → EDL 两段 keep → 出片时长 ±0.2s、checks 齐、srt 落盘、二次渲染可复现、
     无音轨源也能出片。
   - `tests/test_content_loop_edit_tools.py`（工具层，tmp 目录）：edit_plan 写盘往返、
     非法入参结构化失败、edit_render 回写 checks、注册面。
5. **故事探针**：`mcp-server/scripts/story_probe_edit_loop.py`（卡 1.3，终端 implement 卡）承接
   `acc-cvl-edit-1` / `acc-cvl-edit-2` 两条场景证据。