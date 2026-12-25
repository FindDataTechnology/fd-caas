"""剪辑环工具（M5 / add-video-edit-loop）：edit_plan / edit_render（本地 stdio 面，不联网）。"""

import json
import os
from typing import Optional

from ..content_loop import edit


def _load_transcript(transcript):
    """dict / JSON 字符串（首字符 {）/ 存在的 JSON 文件路径 → dict。"""
    if isinstance(transcript, dict):
        return transcript
    if isinstance(transcript, str):
        s = transcript.strip()
        if s.startswith("{"):
            return json.loads(s)
        with open(s, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return transcript


def edit_plan(transcript, target_duration=None, fillers=None, min_silence=0.6,
              source_path=None, source_duration=None, out_path=None) -> dict:
    """逐字稿 → EDL（删静音 / 口癖、可选目标时长、字幕短句、切点）；out_path 给了写 EDL JSON。"""
    try:
        t = _load_transcript(transcript)
        if not isinstance(t, dict):
            raise ValueError("transcript_not_object")
        t = dict(t)
        src = {}
        if source_path:
            src["path"] = source_path
            dur = source_duration
            if dur is None:
                try:
                    dur = edit.probe_duration(source_path)
                except Exception:
                    dur = None
            if dur is not None:
                src["duration"] = dur
                t["duration"] = dur
        elif source_duration is not None:
            src["duration"] = source_duration
            t["duration"] = source_duration
        edl = edit.edit_plan(
            t, target_duration=target_duration, fillers=fillers,
            min_silence=min_silence, source=src,
        )
        if out_path:
            parent = os.path.dirname(str(out_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as fh:
                json.dump(edl, fh, ensure_ascii=False, indent=2)
        return {
            "ok": True,
            "edl": edl,
            "edl_path": out_path,
            "kept_duration": edit.kept_duration(edl["cuts"]),
            "cut_count": len(edl["cuts"]),
            "caption_count": len(edl["captions"]),
        }
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": "invalid_transcript", "message": str(exc)}


def edit_render(edl, source_path=None, out_path=None) -> dict:
    """按 EDL 出片（ffmpeg）；edl 可为 dict / 文件路径 / JSON 字符串；缺 out_path 不猜默认路径。"""
    if out_path is None or str(out_path).strip() == "":
        return {"ok": False, "error": "missing_out_path"}
    edl_path = None
    try:
        if isinstance(edl, dict):
            edl_obj = edl
        elif isinstance(edl, str):
            s = edl.strip()
            if s.startswith("{"):
                edl_obj = json.loads(s)
            else:
                edl_path = s
                with open(s, "r", encoding="utf-8") as fh:
                    edl_obj = json.load(fh)
        else:
            edl_obj = edl
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": "invalid_edl", "details": [str(exc)], "edl_path": None}

    if source_path is None and isinstance(edl_obj, dict):
        src = edl_obj.get("source")
        if isinstance(src, dict):
            source_path = src.get("path")

    parent = os.path.dirname(str(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    result = edit.render_edl(edl_obj, source_path, out_path)
    if result.get("ok") and edl_path:
        try:
            edl_obj["checks"] = result["checks"]
            with open(edl_path, "w", encoding="utf-8") as fh:
                json.dump(edl_obj, fh, ensure_ascii=False, indent=2)
        except OSError:
            pass
    result = dict(result)
    result["edl_path"] = edl_path
    return result