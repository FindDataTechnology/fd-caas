# Tasks: add-video-edit-loop

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 剪辑环（edit-loop）

- [x] T1.1 `mcp-server/mcp_server/content_loop/edit.py`：常量 `EDL_VERSION=1` /
  `DEFAULT_FILLERS=("嗯","呃","啊","额")` / `DEFAULT_MIN_SILENCE=0.6` / `DURATION_TOLERANCE=0.2` /
  `FADE_MS=30` / `CAPTION_MAX_CHARS=16`；纯函数 `clean_text`、`normalize_transcript`、`detect_silences`、
  `detect_fillers`、`build_cuts`、`apply_target_duration`、`kept_duration`、`build_captions`、
  `map_time_to_output`、`to_srt`、`edit_plan`、`validate_edl`；执行层 `probe_duration`、`_has_audio`、
  `render_edl`（ffmpeg filter_complex trim+concat、每段 30ms 音频淡入淡出、成片时长核对、
  逐切点 checks、sidecar srt；grade.lut / audio.bgm 非空 → unsupported_feature）。
  新增 `mcp-server/tests/test_content_loop_edit.py`（纯函数）+ `mcp-server/tests/test_content_loop_edit_render.py`
  （真 ffmpeg，缺 ffmpeg/ffprobe 时 skipif）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_edit.py mcp-server/tests/test_content_loop_edit_render.py`。
- [x] T1.2 工具面 +2：新建 `mcp-server/mcp_server/tools/edit.py`，`edit_plan(transcript, target_duration=None,
  fillers=None, min_silence=0.6, source_path=None, source_duration=None, out_path=None)`（transcript 可为
  dict / JSON 串 / JSON 文件路径；source_path 给了且未给 source_duration 时试 ffprobe 取时长，失败回退
  逐字稿 duration；out_path 给了写 EDL JSON；`ValueError` → `invalid_transcript`）与
  `edit_render(edl, source_path=None, out_path=None)`（edl 可为 dict / 路径 / JSON 串；缺 out_path →
  `missing_out_path`；成功且 edl 是路径时把 checks 回写 EDL 文件）；`main.py` 进 `CANONICAL_TOOLS` 与
  `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加 2 个；`tests/test_hosted_surface.py`
  （stdio 42 → 44）+ 新增 `tests/test_content_loop_edit_tools.py`（含 skipif 的真 ffmpeg 回写用例）。
  验证：`test_content_loop_edit_tools.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_edit_loop.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI；临时目录内 ffmpeg lavfi 合成 6s
  测试源 + 公共逐字稿 → `edit_plan` → `edit_render` → 断言 acc-cvl-edit-1 / acc-cvl-edit-2
  （细则见 design.md §5）。验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_edit_loop.py all`
  → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-edit-loop --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。

## 实现备注（2026-12-26）

- 在本 worktree 直接实现 T1.1–T1.3（未启用 Tide 泵）：新建 `mcp-server/mcp_server/content_loop/edit.py`
  （`EDL_VERSION=1` / `DEFAULT_FILLERS` / `DEFAULT_MIN_SILENCE=0.6` / `DURATION_TOLERANCE=0.2` / `FADE_MS=30` /
  `CAPTION_MAX_CHARS=16`；`clean_text`→`normalize_transcript`→`detect_silences`→`detect_fillers`→`build_cuts`
  （hook 首段 protect_hook）→`apply_target_duration`（仅相邻 over_target 合并）→`apply_grade`/`apply_audio`
  （grade.lut / audio.bgm 非空 → `unsupported_feature`）→`build_captions`/`map_time_to_output`/`to_srt`；
  `validate_edl` 结构化错误码；`probe_duration`/`_has_audio`/`render_edl`（ffmpeg filter_complex trim+concat、
  每段 30ms 音频淡入淡出、无音轨 `-an` + `:a=0`、逐切点 cut-boundary + duration-match checks、sidecar srt、
  `delta>0.2` → `ok False` + `duration_mismatch`））。
- 新建 `mcp-server/mcp_server/tools/edit.py`：`edit_plan(transcript, target_duration=None, fillers=None,
  min_silence=0.6, source_path=None, source_duration=None, out_path=None)`（transcript 可为 dict / JSON 串 /
  JSON 文件路径；source_path 给了试 ffprobe 取时长；out_path 写 EDL；`ValueError`/`OSError` →
  `invalid_transcript`）与 `edit_render(edl, source_path=None, out_path=None)`（缺 out_path →
  `missing_out_path`；非法 EDL → `invalid_edl` + details；edl 是路径时成功回写 `checks`）。
  `main.py` 三处登记（import / `HOSTED_EXCLUDED` / `CANONICAL_TOOLS`）；`tool-surface.json` content-loop 组 +2。
- 新建 `tests/test_content_loop_edit.py`、`tests/test_content_loop_edit_render.py`（真 ffmpeg，缺 ffmpeg/ffprobe
  时 skipif）、`tests/test_content_loop_edit_tools.py`（含真 ffmpeg 回写用例）；`test_hosted_surface.py` /
  `test_mcp_server.py` 计数到 stdio **53**（content-loop 23、hosted 23；change 原文写的 42→44 是立 change 时
  的旧账，实际按当前工具面登记）。
- 实跑判据：`test_content_loop_edit.py` 30 passed；`test_content_loop_edit_render.py` 3 passed；
  `test_content_loop_edit_tools.py` 7 passed；五文件组合（三新 + `test_hosted_surface.py` +
  `test_mcp_server.py`）→ 104 passed, 1 skipped；`selfcheck_surface.py` → `SELFCHECK OK（hosted）：23 工具全部
  commercial`；`story_probe_edit_loop.py all` → `PROBE OK acc-cvl-edit-1` / `PROBE OK acc-cvl-edit-2`
  （未知参数 exit 2）；`openspec validate add-video-edit-loop --strict` → `Change 'add-video-edit-loop' is valid`；
  spec 计数：edit-loop req=5 scen=8、unified-mcp-interface req=1 scen=3；全量 `mcp-server/tests` →
  995 passed, 25 skipped（首轮全量 994 passed, 1 failed：既有并发用例
  `test_caas_video_poll_claim.py::test_concurrent_polls_bill_once` 抖动，单文件连跑 3 次均 4 passed、
  再全量 995 passed）。
- 工具面：stdio 51 → 53（content-loop 21 → 23）；hosted 仍 23。
