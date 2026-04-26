"""
Video processing: appends a still photo to the end of a video.

Strategy for maximum quality:
- Probe the input video (resolution, fps, pixel format, audio).
- Create a short video clip from the photo with matching parameters (CRF 17 = visually lossless).
- Concatenate using filter_complex concat, re-encoding the final output at CRF 17.
  Audio: if source has audio, a silent track is added under the photo segment so
  the output timeline is clean.
"""

import asyncio
import json
import logging
import os
import subprocess
import tempfile

logger = logging.getLogger(__name__)

# CRF 17 is visually lossless for H.264 at any typical bitrate.
# Lower = larger file, 0 = mathematically lossless (huge files, poor compatibility).
OUTPUT_CRF = "17"
OUTPUT_PRESET = "medium"


def _run(cmd: list[str], label: str = "") -> None:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        short_err = result.stderr[-800:] if result.stderr else "(no stderr)"
        raise RuntimeError(f"FFmpeg{' (' + label + ')' if label else ''} failed:\n{short_err}")


def _probe(video_path: str) -> dict:
    result = subprocess.run(
        [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_streams",
            video_path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(result.stdout).get("streams", [])

    video_s = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_s = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not video_s:
        raise ValueError("Входной файл не содержит видеодорожки.")

    # Parse rational fps "num/den"
    fps_raw = video_s.get("r_frame_rate", "30/1")
    num, den = (int(x) for x in fps_raw.split("/"))
    fps = num / den
    # Cap crazy fps values from container metadata
    if fps > 120 or fps < 1:
        fps = 30.0

    return {
        "width": int(video_s["width"]),
        "height": int(video_s["height"]),
        "fps": fps,
        "pix_fmt": video_s.get("pix_fmt", "yuv420p"),
        "has_audio": audio_s is not None,
        "audio_sample_rate": int(audio_s.get("sample_rate", 44100)) if audio_s else 44100,
        "audio_channels": int(audio_s.get("channels", 2)) if audio_s else 2,
    }


async def append_photo_to_video(
    video_path: str,
    photo_path: str,
    duration: float,
) -> str:
    info = await asyncio.to_thread(_probe, video_path)

    w = info["width"]
    h = info["height"]
    fps = info["fps"]
    pix_fmt = info["pix_fmt"]
    has_audio = info["has_audio"]
    sample_rate = info["audio_sample_rate"]
    channels = info["audio_channels"]
    channel_layout = "stereo" if channels >= 2 else "mono"

    output_path = tempfile.mktemp(suffix="_glued.mp4")

    # Scale/pad photo to exactly match video dimensions, preserve aspect ratio
    scale_filter = (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"setsar=1,"
        f"fps={fps:.6f},"
        f"format={pix_fmt}"
    )

    if has_audio:
        # Input 0: main video  Input 1: photo  Input 2: silent audio for photo segment
        filter_complex = (
            f"[1:v]{scale_filter}[imgv];"
            f"[0:v][imgv]concat=n=2:v=1:a=0[outv];"
            f"[0:a][2:a]concat=n=2:v=0:a=1[outa]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-i", video_path,
            "-loop", "1", "-t", str(duration), "-i", photo_path,
            "-f", "lavfi", "-t", str(duration),
            "-i", f"anullsrc=r={sample_rate}:cl={channel_layout}",
            "-filter_complex", filter_complex,
            "-map", "[outv]",
            "-map", "[outa]",
            "-c:v", "libx264", "-crf", OUTPUT_CRF, "-preset", OUTPUT_PRESET,
            "-pix_fmt", pix_fmt,
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            output_path,
        ]
    else:
        filter_complex = (
            f"[1:v]{scale_filter}[imgv];"
            f"[0:v][imgv]concat=n=2:v=1:a=0[outv]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-i", video_path,
            "-loop", "1", "-t", str(duration), "-i", photo_path,
            "-filter_complex", filter_complex,
            "-map", "[outv]",
            "-c:v", "libx264", "-crf", OUTPUT_CRF, "-preset", OUTPUT_PRESET,
            "-pix_fmt", pix_fmt,
            "-an",
            "-movflags", "+faststart",
            output_path,
        ]

    try:
        await asyncio.to_thread(_run, cmd, "concat")
    except Exception:
        if os.path.exists(output_path):
            os.unlink(output_path)
        raise

    return output_path
