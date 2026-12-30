"""ffmpeg helpers: probing recordings, rendering vertical/horizontal clips with chosen audio."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .util import log, popen_low_priority, run_cmd


class MediaError(RuntimeError):
    pass


class RenderCancelled(MediaError):
    """Raised when a render is aborted (CS2 started or the app is closing)."""


# --------------------------------------------------------------------------- #
# Binary lookup / probing
# --------------------------------------------------------------------------- #
def ffmpeg_path(cfg) -> str:
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    cand = Path(cfg.bin_dir) / name
    if cand.exists():
        return str(cand)
    w = shutil.which("ffmpeg")
    if w:
        return w
    raise MediaError("ffmpeg not found: put ffmpeg.exe in the 'bin' folder (or use the packaged RoundReel.exe)")


def ffprobe_path(cfg) -> str:
    name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    cand = Path(cfg.bin_dir) / name
    if cand.exists():
        return str(cand)
    w = shutil.which("ffprobe")
    if w:
        return w
    raise MediaError("ffprobe not found: put ffprobe.exe in the 'bin' folder (or use the packaged RoundReel.exe)")


def _fraction_to_float(v) -> float:
    try:
        s = str(v)
        if "/" in s:
            a, b = s.split("/", 1)
            return float(a) / float(b) if float(b) else 0.0
        return float(s)
    except Exception:
        return 0.0


def probe(cfg, path: str | Path) -> dict:
    """Return basic info about a media file."""
    p = run_cmd([ffprobe_path(cfg), "-v", "error", "-print_format", "json", "-show_format",
                 "-show_streams", str(path)], timeout=60)
    if p.returncode != 0:
        raise MediaError("ffprobe failed: " + p.stderr.decode("utf-8", "replace")[-500:])
    data = json.loads(p.stdout.decode("utf-8", "replace"))
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    fmt = data.get("format") or {}
    duration = 0.0
    try:
        duration = float(fmt.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0 and v is not None:
        try:
            duration = float(v.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0.0
    fps = _fraction_to_float((v or {}).get("avg_frame_rate") or "0") or _fraction_to_float((v or {}).get("r_frame_rate") or "0")
    width = int(v.get("width") or 0) if v else 0
    height = int(v.get("height") or 0) if v else 0
    if not width or not height:
        raise MediaError(f"no video stream in {path}")
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "video_codec": (v or {}).get("codec_name"),
        "audio_streams": len(audios),
        "audio_codecs": [a.get("codec_name") for a in audios],
        "audio_titles": [(a.get("tags") or {}).get("title") for a in audios],
        "size": int(fmt.get("size") or 0),
        "bit_rate": int(fmt.get("bit_rate") or 0) if str(fmt.get("bit_rate") or "").isdigit() else 0,
    }


def sample_frame_brightness(cfg, path: str | Path, duration: float) -> float | None:
    """Sample a few frames of a recording (32x32 grayscale) and return the max mean luma."""
    try:
        ff = ffmpeg_path(cfg)
    except Exception:
        return None
    dur = float(duration or 0.0)
    if dur <= 0.0:
        return None
    times = sorted({round(dur * 0.25, 3), round(dur * 0.5, 3), round(max(0.0, dur - 0.3), 3)})
    vals: list[float] = []
    for t in times:
        try:
            p = run_cmd([ff, "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
                         "-frames:v", "1", "-vf", "scale=32:32,format=gray",
                         "-f", "rawvideo", "-"], timeout=12, binary=True)
        except Exception:
            continue
        if p.returncode == 0 and p.stdout:
            vals.append(sum(p.stdout) / len(p.stdout))
    return max(vals) if vals else None


def is_black_video(cfg, path: str | Path, duration: float, threshold: float = 8.0) -> bool:
    """True when every sampled frame is essentially black (OBS capture produced a black image)."""
    b = sample_frame_brightness(cfg, path, duration)
    return b is not None and b < float(threshold)


# --------------------------------------------------------------------------- #
# Filter graphs
# --------------------------------------------------------------------------- #
def _db(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        f = 0.0
    return f"{f:g}dB"


def audio_graph(audio_cfg: dict, audio_mode: str, n_streams: int, has_music: bool) -> tuple[str, bool]:
    """Build the audio filter chain. Returns (filter_string, uses_music_input)."""
    g = int(audio_cfg.get("game_stream", 0))
    m = int(audio_cfg.get("mic_stream", 1))
    n = max(0, int(n_streams))
    has_mic = n > m and m != g
    mode = audio_mode or "mix"
    if mode not in ("game", "mic", "mix", "mix_music"):
        mode = "mix"
    if mode in ("mic", "mix", "mix_music") and not has_mic:
        mode = "game"
    if mode == "mix_music" and not has_music:
        mode = "mix"

    if mode == "game":
        return f"[0:a:{g}]volume={_db(audio_cfg.get('game_gain_db', 0.0))}[aout]", False
    if mode == "mic":
        return f"[0:a:{m}]volume={_db(audio_cfg.get('mic_gain_db', 0.0))}[aout]", False

    base = "ag"
    if audio_cfg.get("duck_game", True):
        thr = float(audio_cfg.get("duck_threshold", 0.02))
        ratio = float(audio_cfg.get("duck_ratio", 4.0))
        # Sidechain ducking needs the microphone signal in two places (sidechain + mix).
        # Reusing the same [am] label silently dropped the mic from the mix (ffmpeg only
        # linked it to the sidechain), so every "Game + Microphone" clip had game audio only.
        lines = [
            f"[0:a:{g}]volume={_db(audio_cfg.get('mix_game_db', -3.0))}[ag]",
            f"[0:a:{m}]volume={_db(audio_cfg.get('mix_mic_db', 4.0))},asplit=2[am][amsc]",
            f"[ag][amsc]sidechaincompress=threshold={thr:g}:ratio={ratio:g}:attack=20:release=300:makeup=1[agd]",
        ]
        base = "agd"
    else:
        lines = [
            f"[0:a:{g}]volume={_db(audio_cfg.get('mix_game_db', -3.0))}[ag]",
            f"[0:a:{m}]volume={_db(audio_cfg.get('mix_mic_db', 4.0))}[am]",
        ]
    lines.append(f"[{base}][am]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=disabled[mix]")
    used_music = False
    if mode == "mix_music" and has_music:
        used_music = True
        lines.append(f"[1:a:0]volume={_db(audio_cfg.get('music_gain_db', -14.0))}[amus]")
        lines.append("[mix][amus]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:level=disabled[aout]")
    else:
        lines.append("[mix]anull[aout]")
    return ";".join(lines), used_music


def video_graph(fmt: str, target_w: int, target_h: int, src_w: int, src_h: int) -> tuple[str, str]:
    """Blur-pad the video to the target aspect: full gameplay band in the middle, blurred fill around it.
    If the source already has the target aspect, simply scale it."""
    ar_src = (src_w / src_h) if src_h else 0.0
    ar_tgt = (target_w / target_h) if target_h else 0.0
    if ar_src and abs(ar_src - ar_tgt) < 0.01:
        return f"[0:v:0]scale={target_w}:{target_h}:flags=bicubic,format=yuv420p[vout]", "scale"
    bw = max(2, (target_w // 4) // 2 * 2)   # tiny background -> cheap blur, then upscaled
    bh = max(2, (target_h // 4) // 2 * 2)
    graph = (
        f"[0:v:0]split=2[bgs][fgs];"
        f"[bgs]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
        f"boxblur=8:2,scale={target_w}:{target_h}:flags=bilinear,eq=brightness=-0.08:saturation=0.9[bg];"
        f"[fgs]scale={target_w}:-2:flags=bicubic[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[vout]"
    )
    return graph, "blur"


RESOLUTIONS: dict[str, dict[str, tuple[int, int]]] = {
    "1080p": {"vertical": (1080, 1920), "horizontal": (1920, 1080)},
    "720p": {"vertical": (720, 1280), "horizontal": (1280, 720)},
    "480p": {"vertical": (480, 854), "horizontal": (854, 480)},
}
DEFAULT_RESOLUTION = "1080p"


def normalize_resolution(value) -> str:
    v = str(value or "").strip().lower()
    return v if v in RESOLUTIONS else DEFAULT_RESOLUTION


def output_dims(clips_cfg: dict, fmt: str) -> tuple[int, int, str]:
    fmt_norm = "horizontal" if str(fmt).lower() == "horizontal" else "vertical"
    # The resolution preset applies to both orientations; old configs without the key
    # fall back to their explicit width/height values.
    if clips_cfg.get("resolution") is not None:
        w, h = RESOLUTIONS[normalize_resolution(clips_cfg.get("resolution"))][fmt_norm]
        return w, h, fmt_norm
    if fmt_norm == "horizontal":
        return int(clips_cfg.get("horizontal_width", 1920)), int(clips_cfg.get("horizontal_height", 1080)), "horizontal"
    return int(clips_cfg.get("vertical_width", 1080)), int(clips_cfg.get("vertical_height", 1920)), "vertical"


def highlight_segments(clip: dict, clips_cfg: dict) -> list[tuple[float, float]]:
    """Tight segments around each kill (start, duration) relative to the session recording.

    Overlapping/adjacent windows are merged, leaving out the dead time between kills
    (Allstar-style highlight cut).
    """
    pre = max(0.0, float(clips_cfg.get("highlight_pre", 2.5) or 0))
    post = max(0.0, float(clips_cfg.get("highlight_post", 2.0) or 0))
    gap = max(0.0, float(clips_cfg.get("highlight_merge_gap", 0.6) or 0))
    c_start = float(clip.get("start_offset") or 0.0)
    c_end = float(clip.get("end_offset") or (c_start + float(clip.get("duration") or 0.0)))
    if c_end <= c_start:
        c_end = c_start + max(0.1, float(clip.get("duration") or 0.0))
    offsets: list[float] = []
    for k in clip.get("kills") or []:
        try:
            offsets.append(float(k.get("offset")))
        except (TypeError, ValueError):
            continue
    if not offsets:
        return [(round(c_start, 3), round(max(0.1, c_end - c_start), 3))]
    spans: list[list[float]] = []
    for off in sorted(offsets):
        s = max(c_start, off - pre)
        e = min(c_end, off + post)
        if e - s < 0.15:
            continue
        if spans and s <= spans[-1][1] + gap:
            spans[-1][1] = max(spans[-1][1], e)
        else:
            spans.append([s, e])
    if not spans:
        return [(round(c_start, 3), round(max(0.1, c_end - c_start), 3))]
    return [(round(s, 3), round(e - s, 3)) for s, e in spans]


def _suffix_labels(graph: str, idx: int) -> str:
    return re.sub(r"\[([A-Za-z_][A-Za-z0-9_]*)\]", lambda m: f"[{m.group(1)}_{idx}]", graph)


def _video_encoder_args(cfg, encoder: str | None = None) -> list[str]:
    clips_cfg = cfg.section("clips")
    enc = str(encoder or clips_cfg.get("encoder") or "libx264").strip().lower()
    fps = int(clips_cfg.get("fps", 60))
    gop = str(fps * 2)
    qp = int(clips_cfg.get("encoder_qp", 21) or 21)
    if enc in ("amf", "h264_amf"):
        return ["-c:v", "h264_amf", "-usage", "transcoding", "-quality", "high_quality",
                "-rc", "cqp", "-qp_i", str(qp), "-qp_p", str(qp + 1), "-qp_b", str(qp + 3),
                "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", gop]
    if enc in ("nvenc", "h264_nvenc"):
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", str(qp),
                "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", gop]
    if enc in ("qsv", "h264_qsv"):
        return ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", str(qp),
                "-profile:v", "high", "-pix_fmt", "nv12", "-g", gop]
    return ["-c:v", "libx264", "-preset", str(clips_cfg.get("x264_preset", "veryfast")),
            "-crf", str(clips_cfg.get("x264_crf", 20)),
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-g", gop]


def build_render_command(cfg, *, recording: str | Path, prob: dict, start: float, duration: float,
                         fmt: str, audio_mode: str, out_path: str | Path,
                         encoder: str | None = None,
                         segments: list[tuple[float, float]] | None = None) -> tuple[list[str], str]:
    clips_cfg = cfg.section("clips")
    audio_cfg = cfg.section("audio")
    w, h, fmt_norm = output_dims(clips_cfg, fmt)
    vgraph, _ = video_graph(fmt_norm, w, h, int(prob["width"]), int(prob["height"]))
    music = str(audio_cfg.get("music_file") or "")
    has_music = bool(music) and Path(music).exists()
    agraph, use_music = audio_graph(audio_cfg, audio_mode, int(prob.get("audio_streams", 0)), has_music)
    fps = int(clips_cfg.get("fps", 60))
    common_tail = [
        *_video_encoder_args(cfg, encoder),
        "-c:a", "aac", "-b:a", str(clips_cfg.get("audio_bitrate", "192k")), "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        str(out_path),
    ]
    if segments:
        start, duration = segments[0]
    cmd = [ffmpeg_path(cfg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-ss", f"{float(start):.3f}", "-i", str(recording)]
    if use_music:
        cmd += ["-stream_loop", "-1", "-i", music]
    cmd += [
        "-filter_complex", vgraph + ";" + agraph,
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{float(duration):.3f}",
        "-r", str(fps),
        *common_tail,
    ]
    return cmd, fmt_norm


def render_variant(cfg, *, recording: str | Path, prob: dict, start: float, duration: float,
                   fmt: str, audio_mode: str, out_path: str | Path, cancel_check=None,
                   segments: list[tuple[float, float]] | None = None) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".part.mp4")
    clips_cfg = cfg.section("clips")
    primary = str(clips_cfg.get("encoder") or "libx264").strip().lower()
    fallback = str(clips_cfg.get("encoder_fallback") or "libx264").strip().lower()
    encoders = [primary] + ([fallback] if fallback and fallback != primary else [])
    multi = bool(segments and len(segments) > 1)
    last_err: MediaError | None = None

    def _run(cmd: list[str], timeout: float = 600.0) -> None:
        proc = None
        try:
            proc = popen_low_priority(cmd, stderr=subprocess.PIPE)
            deadline = time.time() + timeout
            while True:
                try:
                    _, err = proc.communicate(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    if cancel_check is not None and cancel_check():
                        proc.kill()
                        try:
                            proc.communicate(timeout=5.0)
                        except Exception:
                            pass
                        raise RenderCancelled("Render cancelado")
                    if time.time() > deadline:
                        proc.kill()
                        try:
                            proc.communicate(timeout=5.0)
                        except Exception:
                            pass
                        raise MediaError("ffmpeg timed out after 600s")
            if proc.returncode != 0:
                raise MediaError("ffmpeg failed: " + (err or b"").decode("utf-8", "replace")[-1200:])
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass

    for enc in encoders:
        pieces: list[Path] = []
        try:
            if multi:
                # Render each highlight segment separately. Putting several sidechaincompress
                # (game/mic ducking) chains into one filter_complex makes ffmpeg reuse the first
                # segment's audio in later segments. Then concat the pieces with a final pass
                # (keeps A/V perfectly in sync and avoids AAC priming offsets between cuts).
                assert segments is not None
                n = len(segments)
                log.info("render %s (%s, %s, %s, %d segments)",
                         out_path.name, fmt, audio_mode, enc, n)
                for idx, (seg_start, seg_dur) in enumerate(segments):
                    piece = out_path.with_name(out_path.name + f".seg{idx}.mp4")
                    cmd, _ = build_render_command(cfg, recording=recording, prob=prob,
                                                  start=seg_start, duration=seg_dur, fmt=fmt,
                                                  audio_mode=audio_mode, out_path=piece,
                                                  encoder=enc, segments=None)
                    _run(cmd)
                    if not piece.exists() or piece.stat().st_size < 1024:
                        raise MediaError("ffmpeg produced no usable segment output")
                    pieces.append(piece)
                concat_cmd = [ffmpeg_path(cfg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
                for piece in pieces:
                    concat_cmd += ["-i", str(piece)]
                concat_filter = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(n))
                concat_filter += f"concat=n={n}:v=1:a=1[vout][aout]"
                fps = int(clips_cfg.get("fps", 60))
                concat_cmd += [
                    "-filter_complex", concat_filter, "-map", "[vout]", "-map", "[aout]",
                    "-r", str(fps), *_video_encoder_args(cfg, enc),
                    "-c:a", "aac", "-b:a", str(clips_cfg.get("audio_bitrate", "192k")),
                    "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(tmp),
                ]
                _run(concat_cmd, timeout=180.0)
            else:
                if segments:
                    start, duration = segments[0]
                cmd, fmt_norm = build_render_command(cfg, recording=recording, prob=prob, start=start,
                                                     duration=duration, fmt=fmt, audio_mode=audio_mode,
                                                     out_path=tmp, encoder=enc, segments=None)
                log.info("render %s (%s, %s, %s)", out_path.name, fmt_norm, audio_mode, enc)
                _run(cmd)
            if not tmp.exists() or tmp.stat().st_size < 1024:
                raise MediaError("ffmpeg produced no usable output")
            os.replace(tmp, out_path)
            return out_path
        except RenderCancelled:
            raise
        except MediaError as e:
            last_err = e
            if enc != encoders[-1]:
                log.warning("render %s failed with %s: %s — retrying with %s",
                            out_path.name, enc, str(e)[-400:], encoders[-1])
        except Exception as e:
            last_err = MediaError(str(e))
            if enc != encoders[-1]:
                log.warning("render %s failed with %s: %s — retrying with %s",
                            out_path.name, enc, e, encoders[-1])
        finally:
            for piece in pieces:
                try:
                    if piece.exists():
                        piece.unlink()
                except OSError:
                    pass
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    raise last_err or MediaError("No se pudo renderizar el video")


def make_thumbnail(cfg, recording: str | Path, offset: float, out_path: str | Path, width: int = 480) -> bool:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.stem + ".part.jpg")
    cmd = [ffmpeg_path(cfg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-ss", f"{max(0.0, float(offset)):.3f}", "-i", str(recording),
           "-frames:v", "1", "-vf", f"scale={int(width)}:-2:flags=bicubic", "-q:v", "3", str(tmp)]
    try:
        p = run_cmd(cmd, timeout=60)
        if p.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            log.debug("thumbnail failed at %.2fs: %s", offset, p.stderr.decode("utf-8", "replace")[-300:])
            return False
        os.replace(tmp, out_path)
        return True
    except Exception as e:
        log.debug("thumbnail error: %s", e)
        return False
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def variant_filename(fmt: str, audio_mode: str) -> str:
    safe_audio = audio_mode if audio_mode in ("game", "mic", "mix", "mix_music") else "mix"
    safe_fmt = fmt if fmt in ("vertical", "horizontal") else "vertical"
    return f"{safe_fmt}_{safe_audio}.mp4"
