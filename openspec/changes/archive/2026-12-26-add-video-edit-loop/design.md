# Design: add-video-edit-loop

## 约束

- **不搬开源代码，只借机制**：video-use（MIT）的「逐字稿 → EDL → ffmpeg 逐切点 → 自检」是
  这套设计的骨架；不复制其代码，不新增第三方 Python 依赖（stdlib subprocess 调 `ffmpeg` / `ffprobe`）。
- **CI 有 ffmpeg**：`.github/workflows/ci.yml` 已有 `Install ffmpeg (static build from BtbN releases)`
  一步（GPL 版含 libx264/aac）；本机 `ffmpeg 8.1.1` / `ffprobe` 在 PATH。即便如此，纯函数层
  MUST 不依赖 ffmpeg（CI 单测主力），真渲染测试用 `pytest.mark.skipif(shutil.which(...) is None)`。
- **不碰 M1/M2/M4 的既有契约**：不改 `content_items` / `comment_threads` / `metrics_snapshots` 表；
  本 change 不落库（EDL 是文件，不是表）。
- **确定性**：同一逐字稿 + 同一参数 → 逐字节相同的 EDL（纯函数、无时间/随机数）；
  同一 EDL + 同一源 → 两次渲染时长一致、切点一致。
- **MUST 不静默忽略**：EDL 里 `grade.lut` 或 `audio.bgm` 非空 → `edit_render` 返
  `{ok: false, error: "unsupported_feature", feature: "grade"|"bgm"}`，不出片。
- Python 3.12+（CI）/ 3.13（本机 uv venv）；标准库 + 既有 sqlite 层。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/edit.py`

#### 常量

```python
EDL_VERSION = 1
DEFAULT_FILLERS = ("嗯", "呃", "啊", "额")
DEFAULT_MIN_SILENCE = 0.6      # 秒；词间间隙 ≥ 此值切为 silence 删除段
DURATION_TOLERANCE = 0.2       # 秒；成片时长与保留区间总长的允许偏差
FADE_MS = 30                   # 音频每段淡入/淡出毫秒
CAPTION_MAX_CHARS = 16         # 字幕短句上限（与品牌字幕规范一致）
```

#### EDL JSON 契约（version=1）

```json
{
  "version": 1,
  "source": {"path": "/abs/src.mp4", "duration": 6.0, "fps": null, "size": null},
  "cuts": [
    {"start": 0.0, "end": 0.8, "reason": "silence", "keep": false},
    {"start": 0.8, "end": 1.2, "reason": "hook", "keep": true},
    {"start": 1.2, "end": 1.5, "reason": "filler:嗯", "keep": false}
  ],
  "captions": [{"start": 0.8, "end": 1.2, "text": "大家好"}],
  "grade": {"lut": null, "strength": 0},
  "audio": {"fade_ms": 30, "bgm": null},
  "checks": []
}
```

- `cuts` MUST 首尾相接、不重叠地覆盖 `[0, source.duration]`（四舍五入到 3 位小数）。
- `keep=false` 的 `reason` ∈ `silence` / `filler:<词>` / `over_target`；
  `keep=true` 的 `reason` 首段 `hook`、其余 `speech`。
- `captions[].start/end` 是**源时间轴**（与 cuts 同一坐标系）；`to_srt` 负责映射到成片时间轴。
- `checks` 由 `edit_render` 生成：每项 `{at, kind, ok, ...}`，`at` 是**成片时间轴**秒数。

#### 纯函数（不 import subprocess）

```python
def clean_text(text: str) -> str
```
去掉首尾空白与标点（`，。！？、,.!?…~-—"'“”‘’` 与空白），用于口癖匹配与字幕字数统计。

```python
def normalize_transcript(transcript) -> dict
```
- 入参：dict 或 JSON 字符串；MUST NOT 是其他类型 → `ValueError("transcript_not_object")`。
- `words`：非空 list，每项 `{text: str, start: float, end: float}`（`start ≤ end`，数值型）。
  缺 `words` / 空 list → `ValueError("words_empty")`；缺字段或类型不对 → `ValueError("word_invalid")`；
  `end < start` → `ValueError("word_invalid")`。按 `(start, end)` 升序排序。
- `duration`：可选；缺省 = `max(word.end)`；若给了但 `< max(word.end)` → `ValueError("duration_lt_words")`。
- `silences`：可选显式静音 `[{start, end}]`（校验类型同 cuts；越界裁剪到 `[0, duration]`）。
- 透传 `fps` / `size`（可选）。
- 返回 `{"words": [...], "duration": float, "silences": [...], "fps": ..., "size": ...}`。

```python
def detect_silences(words, duration, min_silence=DEFAULT_MIN_SILENCE, explicit=()) -> list[dict]
```
- 词间/头尾间隙：`[0, words[0].start]`、`[w[i].end, w[i+1].start]`、`[words[-1].end, duration]`，
  长度 `≥ min_silence` → `{"start": s, "end": e}`（3 位小数）。
- 显式 `explicit` 的静音无条件并入。
- 返回按 `start` 升序。

```python
def detect_fillers(words, fillers=DEFAULT_FILLERS) -> list[dict]
```
- 对每个 word：`cleaned = clean_text(word["text"])`；`cleaned in fillers` 或
  `cleaned` 非空且全部字符都在 `"".join(fillers)` 里（吃掉「嗯嗯」这类叠词）→ 命中。
- 返回 `[{"start": w.start, "end": w.end, "reason": f"filler:{cleaned}"}]`。

```python
def build_cuts(words, deletes, duration) -> list[dict]
```
- `deletes` = `detect_silences` + `detect_fillers` 的并集：按 `start` 排序后合并重叠或相邻
  （间隔 ≤ 0.001s）的段，合并段的 `reason` 取起点最早的贡献者。
- 从 0 走到 `duration` 做互补分割：`delete` 之间是 `keep`。`keep` 首段 `reason="hook"`，其余
  `"speech"`。所有数值 `round(x, 3)`；长度 `< 0.005` 的段丢弃。
- 结果必须：`cuts[0]["start"] == 0.0`，`cuts[-1]["end"] == round(duration, 3)`，
  相邻 `prev["end"] == next["start"]`（由构造保证）。

```python
def apply_target_duration(cuts, target_duration) -> list[dict]
```
- `target_duration is None` → 原样返回。`≤ 0` → `ValueError("target_duration_invalid")`。
- `kept_duration(cuts) ≤ target_duration` → 原样返回。
- 否则从前往后保留前 `target_duration` 秒的 keep 素材：跨界的 keep 段切成
  `keep [s, s+remaining]` + `delete [s+remaining, e] reason="over_target"`；其后所有 keep 段
  改为 `keep=false, reason="over_target"`；相邻且同为 `over_target` 的 delete 段合并。
- 结果 `kept_duration` == `target_duration`（±0.001）。

```python
def kept_duration(cuts) -> float
```
`round(sum(c["end"] - c["start"] for c in cuts if c.get("keep")), 3)`。

```python
def build_captions(words, cuts, max_chars=CAPTION_MAX_CHARS) -> list[dict]
```
- 只收**完全落在某个 keep 段内**的词（`w.start ≥ s - 1e-6 且 w.end ≤ e + 1e-6`）；被删段里的词跳过。
- 同一 keep 段内连续词合并成一条字幕，满足其一就开新条：跨 keep 段；或
  `len(当前文本) + len(clean_text(word)) > max_chars`。
- `text = "".join(w["text"].strip() for w in group)`（中文直接拼接，不加标点）；
  `{"start": 首词.start, "end": 末词.end, "text": text}`。

```python
def map_time_to_output(t, cuts) -> float
```
源时间 → 成片时间：`t` 之前所有 keep 段时长之和；若 `t` 落在删除段，返回该点之前已保留的时长
（即删除段起点处的映射值）。`t` 超过末尾 → 返回 `kept_duration(cuts)`。

```python
def to_srt(edl) -> str
```
把 `edl["captions"]` 的起止时间经 `map_time_to_output` 映射后输出 SRT：
```
1
00:00:00,000 --> 00:00:01,200
大家好
```
时间格式 `HH:MM:SS,mmm`（毫秒取整）；每条之间空一行。

```python
def edit_plan(transcript, *, target_duration=None, fillers=None, min_silence=DEFAULT_MIN_SILENCE,
              source=None) -> dict
```
- `t = normalize_transcript(transcript)`；
- `deletes = detect_silences(...) + detect_fillers(..., fillers or DEFAULT_FILLERS)`；
- `cuts = apply_target_duration(build_cuts(t["words"], deletes, t["duration"]), target_duration)`；
- `captions = build_captions(t["words"], cuts)`；
- `source = {"path": src.get("path"), "duration": t["duration"], "fps": src.get("fps", t.get("fps")),
  "size": src.get("size", t.get("size"))}`；
- 返回 §1 契约的 EDL（`grade={"lut": None, "strength": 0}`，`audio={"fade_ms": FADE_MS, "bgm": None}`，
  `checks=[]`）。

```python
def validate_edl(edl) -> list[str]
```
返回错误码列表（空 = 合法）：
- 非 dict → `["not_object"]`（直接返回）；
- `version != 1` → `"unsupported_version"`；`cuts` 非非空 list → `"cuts_empty"`；
- 任一 cut 非 dict / `start`/`end` 非数值 / `end <= start` / `start < 0` → `"cut_invalid"`；
- `cuts[i].start < cuts[i-1].end - 1e-6` → `"cuts_overlap"`；
- 没有任何 `keep=true` 段 → `"no_keep_cut"`；
- `source.duration` 是数值且任一 `cut.end > duration + 1e-3` → `"cut_out_of_source"`。

#### 执行层（subprocess，全部带 timeout）

```python
def probe_duration(path, ffprobe_bin="ffprobe") -> float
```
`[ffprobe_bin, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path]`，
timeout 30；非 0 或解析失败 → `RuntimeError("ffprobe_failed: ...")`。

```python
def _has_audio(path, ffprobe_bin="ffprobe") -> bool
```
`-select_streams a -show_entries stream=codec_type -of csv=p=0 <path>` 输出非空即 True。

```python
def render_edl(edl, source_path, out_path, *, ffmpeg_bin="ffmpeg", ffprobe_bin="ffprobe",
               timeout=180) -> dict
```
1. `errs = validate_edl(edl)`；非空 → `{ok: False, error: "invalid_edl", details: errs}`（不出片）。
2. `(edl.get("grade") or {}).get("lut")` 非空 → `{ok: False, error: "unsupported_feature", feature: "grade"}`；
   `(edl.get("audio") or {}).get("bgm")` 非空 → 同款 `feature: "bgm"`。
3. `source_path` 缺或文件不存在 → `{ok: False, error: "source_missing", source_path}`。
4. `keep = [c for c in cuts if c.get("keep")]`；`fade_s = float(audio.get("fade_ms", FADE_MS)) / 1000`。
5. 组一条 ffmpeg `-filter_complex`：
   - 第 i 段视频：`[0:v]trim=start={s}:end={e},setpts=PTS-STARTPTS[v{i}]`
   - 有音轨时第 i 段音频：`[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS,`
     `afade=t=in:st=0:d={fade_s},afade=t=out:st={out_st}:d={fade_s}[a{i}]`，
     `out_st = max(0.0, round((e - s) - fade_s, 3))`
   - 拼接：`{全部输入}concat=n={N}:v=1:a=1[vout][aout]`（无音轨时 `:v=1:a=0[vout]`）
   - 命令行：`ffmpeg -y -hide_banner -loglevel error -i <src> -filter_complex <graph>
     -map [vout] [-map [aout] -c:a aac -b:a 128k | -an] -c:v libx264 -preset veryfast -crf 23
     -pix_fmt yuv420p -movflags +faststart <out>`；timeout 180。
6. 非 0 退出或输出文件不存在 → `{ok: False, error: "render_failed", message: stderr[-1500:]}`。
7. `out_dur = probe_duration(out_path)`；`kept = kept_duration(keep)`；`delta = abs(out_dur - kept)`。
8. `checks`：
   - 每个 keep 段末尾一条 `{"at": round(cum, 3), "kind": "cut-boundary", "ok": True}`（`cum` 为成片时间轴累计）；
   - 末尾一条 `{"at": round(out_dur, 3), "kind": "duration-match", "ok": delta <= DURATION_TOLERANCE,
     "expected": kept, "delta": round(delta, 3), "tolerance": DURATION_TOLERANCE}`。
9. `captions` 非空 → 写 `<out 去扩展名>.srt`（`to_srt(edl)`，utf-8）；`srt_path` 进返回。
10. 返回 `{ok: delta <= DURATION_TOLERANCE, output_path, output_duration: round(out_dur, 3),
    kept_duration: kept, delta: round(delta, 3), checks, srt_path}`；
    `delta > 容差` 时 `ok=False` 并加 `error: "duration_mismatch"`。

### 2. 工具层（`mcp-server/mcp_server/tools/edit.py`，2 个）

```python
def edit_plan(transcript, target_duration=None, fillers=None, min_silence=0.6,
              source_path=None, source_duration=None, out_path=None) -> dict
```
- `transcript`：dict、JSON 字符串（首字符 `{`）、或存在的 JSON 文件路径（读盘后 parse）。
- `source`：`source_path` 给了 → `{"path": source_path}`；`source_duration` 未给时先试
  `probe_duration(source_path)`（ffprobe 不在/失败则退回逐字稿的 `duration`），拿到就把
  `duration` 注入 transcript（`source.duration` 与 cuts 覆盖区间同一口径）。
- 调 `edit.edit_plan(...)`；`out_path` 给了 → 写 JSON（`os.makedirs(dirname, exist_ok=True)`，
  `json.dump(..., ensure_ascii=False, indent=2)`）。
- 返回 `{ok: True, edl, edl_path, kept_duration, cut_count, caption_count}`；
  `ValueError` → `{ok: False, error: "invalid_transcript", message: str(e)}`（不抛异常）。

```python
def edit_render(edl, source_path=None, out_path=None) -> dict
```
- `edl`：dict / 文件路径 / JSON 字符串；路径形态时记下 `edl_path`。
- `out_path` 缺 → `{ok: False, error: "missing_out_path"}`（不猜默认路径）。
- `source_path` 缺省取 `edl["source"]["path"]`；`out_path` 父目录不存在时创建。
- 调 `render_edl(...)`；成功且 `edl_path` 存在 → `edl["checks"] = checks` 回写该 EDL 文件。
- 返回 `render_edl` 的键 + `edl_path`（结构化失败原样透传，不抛异常）。

### 3. 登记面

- `main.py`：`from .tools.edit import edit_plan, edit_render`；两名字进 `CANONICAL_TOOLS` 与
  `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组 `tools` 追加 `edit_plan`、`edit_render`
  （44 的计数承载在 `tests/test_hosted_surface.py` 的 `STDIO_TOOLS` 清单）。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 2 个 → 44；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改。

### 4. 测试

`mcp-server/tests/test_content_loop_edit.py`（纯函数，无 ffmpeg）：

- normalize：words 乱序 → 按 start 排序；缺 duration → = max end；`duration < max end` → ValueError；
  `words=[]` → ValueError；`words` 缺 `end` → ValueError。
- detect：词间 0.8s 间隙 ≥0.6 → 检出；0.3s 间隙 → 不检出；头部/尾部 ≥0.6 检出；explicit 静音必检出。
- fillers：`嗯` / `嗯嗯` / `啊` 命中（`filler:嗯` 等）；正常词不命中；带标点 `嗯。` 命中。
- build_cuts：给 0.8s 头静音 + 一个 `嗯`（0.3s）+ 1.0s 中间静音 + 1.1s 尾静音 →
  cuts 首尾 0→6.0 连续无重叠；keep 首段 reason=hook；删除段 reason 分别是 silence / filler:嗯 / silence / silence。
- apply_target_duration：kept 2.8 → target 2.0 → kept_duration==2.0（±0.01）且后续 keep 均 `keep=false reason=over_target`。
- build_captions：被删段里的词不进 captions；每条 ≤16 字；字幕不跨删除边界（首条 end ≤ 删除段 start）。
- map_time_to_output / to_srt：cuts keep `[0,2]`、`[3,5]`，caption `3.0→4.0` → srt 里是 `00:00:02,000 --> 00:00:03,000`。
- validate_edl：非法 version / cuts 空 / 无 keep / 区间倒挂 / 重叠 / 越界 各自错误码；合法 EDL → `[]`。
- render 守卫（不跑 ffmpeg）：非法 EDL → `invalid_edl`；`grade.lut="warm"` → `unsupported_feature`/grade；
  `audio.bgm={...}` → `unsupported_feature`/bgm；源文件不存在 → `source_missing`。

`mcp-server/tests/test_content_loop_edit_render.py`（真 ffmpeg；模块级 skipif 缺 ffmpeg/ffprobe）：

- 模块 fixture：`ffmpeg -f lavfi -i testsrc=duration=3:size=320x240:rate=30 -f lavfi -i sine=frequency=440:duration=3 -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac src.mp4`。
- 两段 keep（`[0,1.0]`、`[1.5,2.5]`）+ caption → `render_edl` → `ok is True`、
  `abs(output_duration - 2.0) <= 0.2`、`kept_duration == 2.0`、checks 有 2 条 `cut-boundary`（ok 全 True）
  与 1 条 `duration-match`（ok True）；`srt_path` 存在且首行含 `00:00:00,000`。
- 同一 EDL 渲染两次 → 两次 `output_duration` 差 ≤ 0.05，`cut-boundary` 的 `at` 列表相等。
- 无音轨源（只 `testsrc`）→ 仍 `ok is True`（走 `-an` 分支）。

`mcp-server/tests/test_content_loop_edit_tools.py`（工具层 + 注册面，tmp 目录）：

- `edit_plan(transcript, out_path=tmp/edl.json)` → `ok True`；`json.load(open(out_path)) == res["edl"]`；
  `kept_duration == sum(keep)`；非法 transcript → `invalid_transcript`。
- `edit_render`：`out_path=None` → `missing_out_path`；传 JSON 字符串的非法 EDL → `invalid_edl`。
- 注册：`edit_plan` / `edit_render` 出现在 `tools/edit.py`、`main.py`、`tool-surface.json`；
  `test_hosted_surface.py` 计数 44。
- 真 ffmpeg 路径（`skipif` 缺 ffmpeg 跳过）：`edit_plan(..., out_path=...)` → `edit_render(str(out_path), out_path=out)`
  → 返回 `ok True`，且 EDL 文件里的 `checks` 非空并等于返回值 `checks`。

### 5. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_edit_loop.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；不 import mcp_server（本面是纯本地工具，不经 DB）；每场景独立临时目录
  `tempfile.mkdtemp()`；结束打印 `PROBE OK <scenario-id>`，失败 `PROBE FAIL <scenario-id>: <原因>` 并 exit 1。
- 前置检查：`shutil.which("ffmpeg")` 与 `shutil.which("ffprobe")` 任一缺失 → `PROBE FAIL ...: ffmpeg not found in PATH` exit 1。
- 公共准备 `ensure_source(tmp)`：`ffmpeg -y -loglevel error -f lavfi -i testsrc=duration=6:size=320x240:rate=30
  -f lavfi -i sine=frequency=440:duration=6 -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac src.mp4`（timeout 60）。
- 公共逐字稿（duration=6.0，带 0.8s 头静音、一个 `嗯`、1.0s 中间静音、1.1s 尾静音）：
  `words = [("大家",0.8,1.0),("好",1.0,1.2),("嗯",1.2,1.5),("今天",1.5,1.9),("讲",1.9,2.1),("一个",2.1,2.4),
  ("技巧",2.4,2.8),("第一",3.8,4.1),("先",4.1,4.3),("看",4.3,4.5),("这里",4.5,4.9)]`；
  期望 kept = 6.0 − (0.8+0.3+1.0+1.1) = 2.8s。
- `acc-cvl-edit-1`：
  a) `mcp_server.tools.edit.edit_plan(transcript, source_path=src, out_path=tmp/edl.json)` →
     `ok is True`；EDL 文件存在；
  b) cuts 校验：`cuts[0]["start"] == 0.0`、`cuts[-1]["end"] == 6.0`、相邻连续（`prev.end == next.start`）；
     每条 cut 都有 `reason` 与 `keep`；`keep=True` 的至少 1 条且首条 keep `reason == "hook"`；
     `keep=False` 里同时存在 `reason == "filler:嗯"` 与 `"silence"`；
  c) `edit_render(str(tmp/"edl.json"), out_path=tmp/out1.mp4)`（source 取 `edl.source.path`）→
     `ok is True`；`abs(output_duration - kept_duration) <= 0.2`；`kept_duration == 2.8`；
     `cut-boundary` checks 条数 == keep 段数且 `ok` 全 True；有 1 条 `duration-match` 且 `ok is True`；
     `srt_path` 存在；EDL 文件回写后 `checks` 非空且等于返回值；
  d) 打印 `PROBE OK acc-cvl-edit-1`。
- `acc-cvl-edit-2`：同一 transcript 重新 `edit_plan(...)` 得 EDL；`edit_render` 到 `out_a.mp4` 与
  `out_b.mp4` 两次 → `abs(d_a - d_b) <= 0.05`，且两次 `cut-boundary` 的 `at` 列表逐项相等、
  `duration-match.ok` 均为 True；打印 `PROBE OK acc-cvl-edit-2`。

### 6. 验收环境

- 判据在 worktree 根（runCwd）执行；`mcp-server/.venv/bin/python`（uv 建，`.gitignore` 已忽略）；
  真渲染需要 `ffmpeg` / `ffprobe` 在 PATH（CI 已装；本机 `/opt/homebrew/bin`）。
- 全量 `mcp-server/tests` 绿（基线：M1 后 713 passed / 25 skipped，再叠 M2/M4 的测试）。
- `openspec validate add-video-edit-loop --strict` 0 警告（每条 Requirement ≤500 字符）。
- 探针：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_edit_loop.py all` → 2 个 `PROBE OK`。

## 取舍

- **为什么 `edit_plan` 吃逐字稿而不是调 ASR**：故事 acceptance 的输入就是「一段逐字稿」；
  ASR 选型（whisper 本地 / 云 ASR）是独立决策，不该阻塞确定性剪辑面。`edit_transcribe` 留给 P2，
  EDL 契约不变。
- **为什么用 `filter_complex` 单命令 trim+concat，而不是逐段切片再 concat demuxer**：
  单进程少 IO、少中间文件、失败面小；每段 `afade` 直接挂在各段 `atrim` 之后，天然做到
  「每个切点 30ms 淡入淡出」，不会在拼接处爆音。无音轨源走 `:a=0` 分支。
- **为什么 `captions` 存源时间轴、`checks.at` 存成片时间轴**：captions 与 cuts 同一坐标系，
  重排/再计划都不失真；`to_srt` 负责一次性映射成片时间。checks 是成片事实，用成片时间轴。
- **为什么 v0 不做 LUT / BGM / 烧字幕**：ffmpeg 滤镜链一多，跨平台（brew 版 vs BtbN 静态版）
  行为差异就大；先把「切 + 拼 + 淡入淡出 + 时长自检 + srt」做确定性，其余字段在 EDL 里
  声明但遇值即 `unsupported_feature`（诚实失败，不假装已做）。
- **为什么 `edit_render` 把 checks 回写 EDL 文件**：蓝图 acceptance 写的是
  「EDL 的 cuts 列出了保留/删除区间…每个切点有 checks 自检记录」——EDL 文件本身要成为
  可审的完成凭证，所以传路径时回写。
- **为什么容差是 ±0.2s**：ffprobe 的 `format.duration` 受音视频流封装（AAC 帧 1024 样本 +
  mp4 edit list）影响，会有几十毫秒偏差；0.2s 与蓝图 acceptance 一致。

## 验证

1. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_edit.py mcp-server/tests/test_content_loop_edit_render.py mcp-server/tests/test_content_loop_edit_tools.py mcp-server/tests/test_hosted_surface.py`
2. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` → 全量绿
3. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`
4. `openspec validate add-video-edit-loop --strict` → valid
5. `node <paas-tide-pump>/scripts/check-product-blueprint.mjs --root . --strict product-blueprints/caas-video-loop.yaml` → OK（8 stories, version 4）
6. `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_edit_loop.py all` → 2 个 `PROBE OK`