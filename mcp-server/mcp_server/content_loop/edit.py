"""剪辑环 v0（M5 / add-video-edit-loop）：逐字稿 → EDL → ffmpeg 逐切点 → 自检。

- 纯函数层（不依赖 ffmpeg）：clean_text / normalize_transcript / detect_silences / detect_fillers /
  build_cuts / apply_target_duration / kept_duration / build_captions / map_time_to_output / to_srt /
  edit_plan / validate_edl
- 执行层（stdlib subprocess 调 ffmpeg / ffprobe，全部带 timeout）：probe_duration / _has_audio /
  render_edl

EDL（version=1）是文件不是表：cuts 首尾相接覆盖 [0, duration]；captions 用源时间轴；checks.at 用成片时间轴。
"""

import json
import math
import os
import re
import subprocess

EDL_VERSION = 1
DEFAULT_FILLERS = ("嗯", "呃", "啊", "额")
DEFAULT_MIN_SILENCE = 0.6
DURATION_TOLERANCE = 0.2
FADE_MS = 30
CAPTION_MAX_CHARS = 16

_PUNCT = set("，。！？、,.!?…~-—\"'“”‘’")


# ── 纯函数 ──────────────────────────────────────────────────────────────────


def clean_text(text: str) -> str:
    """去掉首尾空白与标点（用于口癖匹配与字幕字数统计）。"""
    s = str(text)
    while s and (s[0].isspace() or s[0] in _PUNCT):
        s = s[1:]
    while s and (s[-1].isspace() or s[-1] in _PUNCT):
        s = s[:-1]
    return s


def _is_number(v) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def normalize_transcript(transcript) -> dict:
    """逐字稿归一化：words 校验并排序；duration 缺省 = max(word.end)；显式 silences 裁剪。"""
    if isinstance(transcript, str):
        try:
            transcript = json.loads(transcript)
        except ValueError:
            raise ValueError("transcript_not_object")
    if not isinstance(transcript, dict):
        raise ValueError("transcript_not_object")

    raw_words = transcript.get("words")
    if not isinstance(raw_words, list) or len(raw_words) == 0:
        raise ValueError("words_empty")
    words = []
    for w in raw_words:
        if not isinstance(w, dict):
            raise ValueError("word_invalid")
        text = w.get("text")
        start = w.get("start")
        end = w.get("end")
        if not isinstance(text, str) or not _is_number(start) or not _is_number(end):
            raise ValueError("word_invalid")
        if end < start:
            raise ValueError("word_invalid")
        words.append({"text": text, "start": float(start), "end": float(end)})
    words.sort(key=lambda x: (x["start"], x["end"]))
    max_end = max(w["end"] for w in words)

    duration = transcript.get("duration")
    if duration is None:
        duration = max_end
    else:
        if not _is_number(duration):
            raise ValueError("duration_invalid")
        duration = float(duration)
        if duration < max_end:
            raise ValueError("duration_lt_words")

    silences = []
    raw_silences = transcript.get("silences")
    if raw_silences is not None:
        if not isinstance(raw_silences, list):
            raise ValueError("silence_invalid")
        for s in raw_silences:
            if not isinstance(s, dict) or not _is_number(s.get("start")) or not _is_number(s.get("end")):
                raise ValueError("silence_invalid")
            start = max(0.0, float(s["start"]))
            end = min(duration, float(s["end"]))
            if end <= start:
                continue
            silences.append({"start": start, "end": end})
        silences.sort(key=lambda x: (x["start"], x["end"]))

    return {
        "words": words,
        "duration": duration,
        "silences": silences,
        "fps": transcript.get("fps"),
        "size": transcript.get("size"),
    }


def detect_silences(words, duration, min_silence=DEFAULT_MIN_SILENCE, explicit=()) -> list[dict]:
    """词间/头尾间隙 ≥ min_silence → 静音段；显式静音无条件并入。"""
    out = []
    if words:
        gaps = []
        gaps.append((0.0, words[0]["start"]))
        for i in range(len(words) - 1):
            gaps.append((words[i]["end"], words[i + 1]["start"]))
        gaps.append((words[-1]["end"], duration))
    else:
        gaps = [(0.0, duration)]
    for s, e in gaps:
        if e - s >= min_silence - 1e-9:
            out.append({"start": round(s, 3), "end": round(e, 3)})
    for s in explicit or ():
        if isinstance(s, dict) and _is_number(s.get("start")) and _is_number(s.get("end")):
            out.append({"start": round(float(s["start"]), 3), "end": round(float(s["end"]), 3)})
    out.sort(key=lambda x: (x["start"], x["end"]))
    return out


def detect_fillers(words, fillers=DEFAULT_FILLERS) -> list[dict]:
    """口癖词：cleaned 在 fillers 里，或非空且每个字符都在 fillers 拼接串里。"""
    filler_set = set(fillers)
    filler_chars = set("".join(fillers))
    out = []
    for w in words:
        cleaned = clean_text(w["text"])
        if not cleaned:
            continue
        hit = cleaned in filler_set or all(ch in filler_chars for ch in cleaned)
        if hit:
            out.append({"start": w["start"], "end": w["end"], "reason": f"filler:{cleaned}"})
    return out


def _finalize_segments(segments, duration):
    """round 3 位；丢弃 < 0.005 的段并修正相邻边界；保证首 0 尾 duration。"""
    segs = []
    for s in segments:
        start = round(float(s["start"]), 3)
        end = round(float(s["end"]), 3)
        segs.append({"start": start, "end": end, "reason": s["reason"], "keep": bool(s["keep"])})
    i = 0
    while i < len(segs):
        if segs[i]["end"] - segs[i]["start"] < 0.005:
            if i + 1 < len(segs):
                segs[i + 1]["start"] = segs[i]["start"]
            elif i > 0:
                segs[i - 1]["end"] = segs[i]["end"]
            segs.pop(i)
            continue
        i += 1
    if segs:
        segs[0]["start"] = 0.0
        segs[-1]["end"] = round(float(duration), 3)
    return segs


def build_cuts(words, deletes, duration) -> list[dict]:
    """deletes 合并后对 [0, duration] 做互补分割；keep 首段 hook，其余 speech。"""
    dur = float(duration)
    cleaned = []
    for d in deletes or ():
        s = max(0.0, float(d["start"]))
        e = min(dur, float(d["end"]))
        if e <= s:
            continue
        cleaned.append({"start": s, "end": e, "reason": d.get("reason") or "silence"})
    cleaned.sort(key=lambda x: (x["start"], x["end"]))
    merged = []
    for d in cleaned:
        if merged and d["start"] <= merged[-1]["end"] + 0.001:
            if d["end"] > merged[-1]["end"]:
                merged[-1]["end"] = d["end"]
        else:
            merged.append(dict(d))

    segments = []
    cur = 0.0
    keep_index = 0
    for d in merged:
        if d["start"] > cur:
            segments.append({"start": cur, "end": d["start"],
                             "reason": "hook" if keep_index == 0 else "speech", "keep": True})
            keep_index += 1
        segments.append({"start": d["start"], "end": d["end"], "reason": d["reason"], "keep": False})
        cur = max(cur, d["end"])
    if cur < dur:
        segments.append({"start": cur, "end": dur,
                         "reason": "hook" if keep_index == 0 else "speech", "keep": True})
    return _finalize_segments(segments, dur)


def kept_duration(cuts) -> float:
    return round(sum(c["end"] - c["start"] for c in cuts if c.get("keep")), 3)


def apply_target_duration(cuts, target_duration) -> list[dict]:
    """把 keep 素材从前往后截到 target_duration 秒；截掉的改 keep=false reason=over_target。"""
    if target_duration is None:
        return cuts
    if not _is_number(target_duration) or float(target_duration) <= 0:
        raise ValueError("target_duration_invalid")
    target = float(target_duration)
    if kept_duration(cuts) <= target + 1e-9:
        return cuts

    remaining = target
    out = []
    for c in cuts:
        if not c.get("keep"):
            out.append(dict(c))
            continue
        start = float(c["start"])
        end = float(c["end"])
        seg_len = end - start
        if remaining <= 1e-9:
            out.append({"start": start, "end": end, "reason": "over_target", "keep": False})
        elif seg_len <= remaining + 1e-9:
            out.append({"start": start, "end": end, "reason": c["reason"], "keep": True})
            remaining -= seg_len
        else:
            split = round(start + remaining, 3)
            out.append({"start": start, "end": split, "reason": c["reason"], "keep": True})
            out.append({"start": split, "end": end, "reason": "over_target", "keep": False})
            remaining = 0.0

    # 相邻且同为 over_target 的 delete 段合并
    merged = []
    for seg in out:
        if (merged and not seg["keep"] and not merged[-1]["keep"]
                and seg["reason"] == "over_target" and merged[-1]["reason"] == "over_target"):
            merged[-1]["end"] = seg["end"]
        else:
            merged.append(dict(seg))
    return merged


def build_captions(words, cuts, max_chars=CAPTION_MAX_CHARS) -> list[dict]:
    """完全落在 keep 段内的词按短句上限合并成字幕（源时间轴）。"""
    keep_segs = [c for c in cuts if c.get("keep")]
    captions = []
    for seg in keep_segs:
        s, e = seg["start"], seg["end"]
        inner = [w for w in words if w["start"] >= s - 1e-6 and w["end"] <= e + 1e-6]
        group = []
        group_len = 0
        for w in inner:
            stripped = w["text"].strip()
            if not stripped:
                continue
            add_len = len(clean_text(w["text"]))
            if group and group_len + add_len > max_chars:
                captions.append({
                    "start": group[0]["start"],
                    "end": group[-1]["end"],
                    "text": "".join(x["text"].strip() for x in group),
                })
                group = []
                group_len = 0
            group.append(w)
            group_len += len(stripped)
        if group:
            captions.append({
                "start": group[0]["start"],
                "end": group[-1]["end"],
                "text": "".join(x["text"].strip() for x in group),
            })
    return captions


def map_time_to_output(t, cuts) -> float:
    """源时间 → 成片时间；落在删除段 → 该点之前已保留的时长；超过末尾 → kept_duration。"""
    t = float(t)
    acc = 0.0
    for c in cuts:
        if not c.get("keep"):
            continue
        start = float(c["start"])
        end = float(c["end"])
        if t >= end:
            acc += end - start
        elif t > start:
            acc += t - start
    return round(acc, 3)


def _srt_time(t) -> str:
    ms = int(round(float(t) * 1000))
    if ms < 0:
        ms = 0
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(edl) -> str:
    """把 captions（源时间轴）映射到成片时间轴并输出 SRT。"""
    cuts = edl.get("cuts") or []
    blocks = []
    for i, cap in enumerate(edl.get("captions") or [], start=1):
        start = map_time_to_output(cap["start"], cuts)
        end = map_time_to_output(cap["end"], cuts)
        blocks.append(f"{i}\n{_srt_time(start)} --> {_srt_time(end)}\n{cap['text']}\n")
    return "\n".join(blocks)


def edit_plan(transcript, *, target_duration=None, fillers=None, min_silence=DEFAULT_MIN_SILENCE,
              source=None) -> dict:
    """逐字稿 → EDL（纯函数、确定性）。"""
    t = normalize_transcript(transcript)
    deletes = (
        detect_silences(t["words"], t["duration"], min_silence=min_silence,
                        explicit=t["silences"])
        + detect_fillers(t["words"], fillers or DEFAULT_FILLERS)
    )
    cuts = apply_target_duration(build_cuts(t["words"], deletes, t["duration"]), target_duration)
    captions = build_captions(t["words"], cuts)
    src = source if isinstance(source, dict) else {}
    return {
        "version": EDL_VERSION,
        "source": {
            "path": src.get("path"),
            "duration": t["duration"],
            "fps": src.get("fps", t.get("fps")),
            "size": src.get("size", t.get("size")),
        },
        "cuts": cuts,
        "captions": captions,
        "grade": {"lut": None, "strength": 0},
        "audio": {"fade_ms": FADE_MS, "bgm": None},
        "checks": [],
    }


def validate_edl(edl) -> list[str]:
    """EDL 合法性；返回错误码列表（去重、保序；空 = 合法）。"""
    if not isinstance(edl, dict):
        return ["not_object"]
    errors = []

    def add(code):
        if code not in errors:
            errors.append(code)

    if edl.get("version") != EDL_VERSION:
        add("unsupported_version")
    cuts = edl.get("cuts")
    if not isinstance(cuts, list) or len(cuts) == 0:
        add("cuts_empty")
        cuts = []
    valid_geometry = []
    for c in cuts:
        if not isinstance(c, dict):
            add("cut_invalid")
            continue
        start = c.get("start")
        end = c.get("end")
        if not _is_number(start) or not _is_number(end) or end <= start or start < 0:
            add("cut_invalid")
            continue
        valid_geometry.append((float(start), float(end)))
    for i in range(1, len(valid_geometry)):
        if valid_geometry[i][0] < valid_geometry[i - 1][1] - 1e-6:
            add("cuts_overlap")
            break
    if cuts and not any(isinstance(c, dict) and c.get("keep") is True for c in cuts):
        add("no_keep_cut")
    src = edl.get("source")
    if isinstance(src, dict) and _is_number(src.get("duration")):
        dur = float(src["duration"])
        if any(end > dur + 1e-3 for _, end in valid_geometry):
            add("cut_out_of_source")
    return errors


# ── 执行层（subprocess，全部带 timeout）──────────────────────────────────────


def probe_duration(path, ffprobe_bin="ffprobe") -> float:
    cmd = [ffprobe_bin, "-v", "error", "-show_entries", "format=duration",
           "-of", "default=nw=1:nk=1", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"ffprobe_failed: {exc}")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe_failed: {(proc.stderr or '').strip()[:300]}")
    try:
        return float(proc.stdout.strip())
    except ValueError:
        raise RuntimeError(f"ffprobe_failed: bad output {proc.stdout!r}")


def _has_audio(path, ffprobe_bin="ffprobe") -> bool:
    cmd = [ffprobe_bin, "-v", "error", "-select_streams", "a",
           "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and bool((proc.stdout or "").strip())


def render_edl(edl, source_path, out_path, *, ffmpeg_bin="ffmpeg", ffprobe_bin="ffprobe",
               timeout=180) -> dict:
    """按 EDL 用 ffmpeg filter_complex 逐段 trim+concat 出片，核对时长并写切点 checks。"""
    errs = validate_edl(edl)
    if errs:
        return {"ok": False, "error": "invalid_edl", "details": errs}
    grade = edl.get("grade") or {}
    if isinstance(grade, dict) and grade.get("lut"):
        return {"ok": False, "error": "unsupported_feature", "feature": "grade"}
    audio = edl.get("audio") or {}
    if isinstance(audio, dict) and audio.get("bgm"):
        return {"ok": False, "error": "unsupported_feature", "feature": "bgm"}
    if not source_path or not os.path.exists(str(source_path)):
        return {"ok": False, "error": "source_missing", "source_path": source_path}

    keep = [c for c in edl["cuts"] if c.get("keep")]
    fade_s = float(audio.get("fade_ms", FADE_MS)) / 1000.0
    has_audio = _has_audio(source_path, ffprobe_bin=ffprobe_bin)

    parts = []
    for i, c in enumerate(keep):
        s, e = c["start"], c["end"]
        parts.append(f"[0:v]trim=start={s}:end={e},setpts=PTS-STARTPTS[v{i}]")
        if has_audio:
            out_st = max(0.0, round((e - s) - fade_s, 3))
            parts.append(
                f"[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d={fade_s},afade=t=out:st={out_st}:d={fade_s}[a{i}]"
            )
    if has_audio:
        parts.append("".join(f"[v{i}][a{i}]" for i in range(len(keep)))
                     + f"concat=n={len(keep)}:v=1:a=1[vout][aout]")
    else:
        parts.append("".join(f"[v{i}]" for i in range(len(keep)))
                     + f"concat=n={len(keep)}:v=1:a=0[vout]")
    graph = ";".join(parts)

    out_dir = os.path.dirname(str(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source_path),
           "-filter_complex", graph, "-map", "[vout]"]
    if has_audio:
        cmd += ["-map", "[aout]", "-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out_path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "render_failed", "message": "ffmpeg timeout"}
    except OSError as exc:
        return {"ok": False, "error": "render_failed", "message": str(exc)}
    if proc.returncode != 0 or not os.path.exists(str(out_path)):
        return {"ok": False, "error": "render_failed",
                "message": (proc.stderr or "")[-1500:]}

    out_dur = probe_duration(out_path, ffprobe_bin=ffprobe_bin)
    kept = kept_duration(keep)
    delta = abs(out_dur - kept)

    checks = []
    cum = 0.0
    for c in keep:
        cum += c["end"] - c["start"]
        checks.append({"at": round(cum, 3), "kind": "cut-boundary", "ok": True})
    checks.append({
        "at": round(out_dur, 3), "kind": "duration-match",
        "ok": delta <= DURATION_TOLERANCE, "expected": kept,
        "delta": round(delta, 3), "tolerance": DURATION_TOLERANCE,
    })

    srt_path = None
    if edl.get("captions"):
        srt_path = os.path.splitext(str(out_path))[0] + ".srt"
        with open(srt_path, "w", encoding="utf-8") as fh:
            fh.write(to_srt(edl))

    result = {
        "ok": delta <= DURATION_TOLERANCE,
        "output_path": str(out_path),
        "output_duration": round(out_dur, 3),
        "kept_duration": kept,
        "delta": round(delta, 3),
        "checks": checks,
        "srt_path": srt_path,
    }
    if not result["ok"]:
        result["error"] = "duration_mismatch"
    return result