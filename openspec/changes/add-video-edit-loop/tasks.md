# Tasks: add-video-edit-loop

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 剪辑环（edit-loop）

- [ ] T1.1 `mcp-server/mcp_server/content_loop/edit.py`：常量 `EDL_VERSION=1` /
  `DEFAULT_FILLERS=("嗯","呃","啊","额")` / `DEFAULT_MIN_SILENCE=0.6` / `DURATION_TOLERANCE=0.2` /
  `FADE_MS=30` / `CAPTION_MAX_CHARS=16`；纯函数 `clean_text`、`normalize_transcript`、`detect_silences`、
  `detect_fillers`、`build_cuts`、`apply_target_duration`、`kept_duration`、`build_captions`、
  `map_time_to_output`、`to_srt`、`edit_plan`、`validate_edl`；执行层 `probe_duration`、`_has_audio`、
  `render_edl`（ffmpeg filter_complex trim+concat、每段 30ms 音频淡入淡出、成片时长核对、
  逐切点 checks、sidecar srt；grade.lut / audio.bgm 非空 → unsupported_feature）。
  新增 `mcp-server/tests/test_content_loop_edit.py`（纯函数）+ `mcp-server/tests/test_content_loop_edit_render.py`
  （真 ffmpeg，缺 ffmpeg/ffprobe 时 skipif）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_edit.py mcp-server/tests/test_content_loop_edit_render.py`。
- [ ] T1.2 工具面 +2：新建 `mcp-server/mcp_server/tools/edit.py`，`edit_plan(transcript, target_duration=None,
  fillers=None, min_silence=0.6, source_path=None, source_duration=None, out_path=None)`（transcript 可为
  dict / JSON 串 / JSON 文件路径；source_path 给了且未给 source_duration 时试 ffprobe 取时长，失败回退
  逐字稿 duration；out_path 给了写 EDL JSON；`ValueError` → `invalid_transcript`）与
  `edit_render(edl, source_path=None, out_path=None)`（edl 可为 dict / 路径 / JSON 串；缺 out_path →
  `missing_out_path`；成功且 edl 是路径时把 checks 回写 EDL 文件）；`main.py` 进 `CANONICAL_TOOLS` 与
  `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加 2 个；`tests/test_hosted_surface.py`
  （stdio 42 → 44）+ 新增 `tests/test_content_loop_edit_tools.py`（含 skipif 的真 ffmpeg 回写用例）。
  验证：`test_content_loop_edit_tools.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [ ] T1.3 故事探针 `mcp-server/scripts/story_probe_edit_loop.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI；临时目录内 ffmpeg lavfi 合成 6s
  测试源 + 公共逐字稿 → `edit_plan` → `edit_render` → 断言 acc-cvl-edit-1 / acc-cvl-edit-2
  （细则见 design.md §5）。验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_edit_loop.py all`
  → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-edit-loop --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。