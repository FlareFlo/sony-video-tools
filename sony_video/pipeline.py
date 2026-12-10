"""Tool preflight, transcode pipeline, batch runner, and post-transcode verification."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sony_video.mp4 import (
    PreflightError,
    SourceAnalysis,
    analyze_source,
    copy_nrtm,
    find_nrtm_meta,
    probe_media,
    stream_by_type,
)


@dataclass(frozen=True)
class TranscodePreset:
    """Encoder settings for a named transcode preset."""

    name: str
    crf: int
    svt_preset: int = 4
    expected_codec: str = "av1"


PRESETS: dict[str, TranscodePreset] = {
    "4k60": TranscodePreset(name="4k60", crf=24, svt_preset=4),
    "4k120": TranscodePreset(name="4k120", crf=34, svt_preset=4),
}


def find_gyroflow() -> str | None:
    """Locate optional gyroflow CLI binary via $GYROFLOW_BIN, PATH, or ~/Desktop/Gyroflow."""
    candidates = [
        os.environ.get("GYROFLOW_BIN", ""),
        shutil.which("gyroflow") or "",
        os.path.expanduser("~/Desktop/Gyroflow/gyroflow"),
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def check_tools(quiet: bool = False) -> tuple[bool, str | None]:
    """Verify required and optional tools; return (ok, gyroflow_bin)."""
    missing = 0
    if not quiet:
        print("=== sony-video preflight ===")

    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        ver_out = subprocess.check_output(["ffmpeg", "-version"], text=True, stderr=subprocess.DEVNULL)
        first_line = ver_out.splitlines()[0] if ver_out else ffmpeg_path
        enc_out = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-encoders"], text=True, stderr=subprocess.DEVNULL
        )
        if "libsvtav1" in enc_out:
            if not quiet:
                print(f"[OK]       ffmpeg (libsvtav1): {first_line}")
        else:
            print(f"[MISSING]  ffmpeg lacks libsvtav1 encoder: {first_line}", file=sys.stderr)
            missing += 1
    else:
        print("[MISSING]  ffmpeg not found in PATH", file=sys.stderr)
        missing += 1

    for tool, hint in (("ffprobe", "ffprobe"), ("MP4Box", "MP4Box (gpac)")):
        resolved = shutil.which(tool)
        if resolved:
            if not quiet:
                print(f"[OK]       {tool}: {resolved}")
        else:
            print(f"[MISSING]  {hint} not found in PATH", file=sys.stderr)
            missing += 1

    gyroflow_bin = find_gyroflow()
    if not quiet:
        if gyroflow_bin:
            print(f"[OK]       gyroflow (optional): {gyroflow_bin}")
        else:
            print("[OPTIONAL] gyroflow not found (Gyroflow CLI check will be skipped)")

    return missing == 0, gyroflow_bin


def default_output_path(src: str) -> str:
    """Return `<input-stem>.av1.mp4` next to src."""
    p = Path(src)
    return str(p.with_suffix(".av1.mp4"))


def run_gyroflow_check(gyroflow_bin: str, dst: str) -> tuple[str, list[dict] | None]:
    """Run `gyroflow --export-metadata 3` into a temporary JSON and clean it up."""
    fd, tmp_json = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        proc = subprocess.run(
            [gyroflow_bin, "--export-metadata", f"3:{tmp_json}", dst],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if proc.returncode != 0:
            return "error", None
        with open(tmp_json) as f:
            return "ok", json.load(f)
    except Exception:
        return "error", None
    finally:
        try:
            os.unlink(tmp_json)
        except OSError:
            pass


def verify_output(
    src: str,
    dst: str,
    analysis: SourceAnalysis,
    preset: TranscodePreset,
    gyroflow_bin: str | None,
) -> bool:
    """Validate transcoded output streams, metadata, and optional Gyroflow IMU; print summary."""
    src_info, dst_info = analysis.info, probe_media(dst)
    src_size, dst_size = os.path.getsize(src), os.path.getsize(dst)
    src_bps = int(src_info["format"].get("bit_rate", 0))
    dst_bps = int(dst_info["format"].get("bit_rate", 0))

    src_v, dst_v = stream_by_type(src_info, "video"), stream_by_type(dst_info, "video")
    dst_a = stream_by_type(dst_info, "audio")
    src_r, dst_r = stream_by_type(src_info, "data", "rtmd"), stream_by_type(dst_info, "data", "rtmd")
    src_nrtm, dst_nrtm = find_nrtm_meta(src) is not None, find_nrtm_meta(dst) is not None

    v_src_frames = src_v.get("nb_frames") if src_v else None
    v_dst_frames = dst_v.get("nb_frames") if dst_v else None
    r_src_frames = src_r.get("nb_frames") if src_r else None
    r_dst_frames = dst_r.get("nb_frames") if dst_r else None

    errors: list[str] = []
    if not dst_v or dst_v.get("codec_name") != preset.expected_codec:
        errors.append(f"missing {preset.expected_codec} video stream")
    elif src_v and v_dst_frames != v_src_frames:
        errors.append(f"video frame mismatch ({v_dst_frames} != {v_src_frames})")

    rtmd_dropped = analysis.rtmd_action == "drop"
    if src_r and not rtmd_dropped:
        if not dst_r:
            errors.append("missing rtmd stream")
        elif r_dst_frames != r_src_frames:
            errors.append(f"rtmd sample mismatch ({r_dst_frames} != {r_src_frames})")
    if src_nrtm and not dst_nrtm:
        errors.append("missing nrtm meta box")

    if not analysis.expects_imu:
        gf_detail = "skipped (no IMU in source)"
    elif gyroflow_bin is None:
        gf_detail = "skipped"
    else:
        gf_status, frames = run_gyroflow_check(gyroflow_bin, dst)
        if gf_status != "ok" or frames is None:
            gf_detail = "error"
            errors.append("Gyroflow CLI returned an error")
        elif not frames:
            gf_detail = "no frame metadata"
            errors.append("Gyroflow returned empty metadata")
        else:
            has_imu = any(
                fr.get("org_acc") != [0.0, 0.0, 0.0] or fr.get("org_gyro") != [0.0, 0.0, 0.0]
                for fr in frames
            )
            if not has_imu:
                gf_detail = "no IMU data detected"
                errors.append("Gyroflow did not detect IMU data")
            else:
                gf_detail = f"ok ({len(frames)} frames, IMU + lens data)"

    saved_pct = (1.0 - dst_size / src_size) * 100.0 if src_size else 0.0
    print(f"\n=== {preset.name} summary: {dst} ===")
    print(f"Size:     {src_size / 1e6:.1f} MB -> {dst_size / 1e6:.1f} MB (-{saved_pct:.1f}%)")
    print(f"Bitrate:  {src_bps / 1e6:.1f} Mbps -> {dst_bps / 1e6:.1f} Mbps")
    v_frames = v_dst_frames or "?"
    v_codec = dst_v.get("codec_name", "none") if dst_v else "none"
    a_codec = dst_a.get("codec_name", "none") if dst_a else "none"
    print(f"Video:    {v_codec} ({v_frames} frames)")
    print(f"Audio:    {a_codec}")
    r_frames = r_dst_frames or "?"
    if rtmd_dropped and not dst_r:
        rtmd_str = "dropped"
    else:
        rtmd_str = f"{r_frames} samples" if dst_r else "none"
    nrtm_str = "ok" if dst_nrtm else "missing"
    print(f"Metadata: rtmd ({rtmd_str}), nrtm ({nrtm_str})")
    print(f"Gyroflow: {gf_detail}")

    if errors:
        print("Sanity check FAILED: " + "; ".join(errors), file=sys.stderr)
        return False
    return True


def transcode_file(
    preset_name: str,
    src: str,
    dst: str | None = None,
    *,
    allow_transcoded: bool = False,
    allow_non_bt709: bool = False,
    drop_rtmd: bool = False,
    keep_rtmd: bool = False,
    crf_override: int | None = None,
    svt_preset_override: int | None = None,
    overwrite: bool = False,
    gyroflow_bin: str | None = None,
    tools_checked: bool = False,
) -> int:
    """Transcode a single Sony MP4 using the given preset; return exit code."""
    preset = PRESETS[preset_name]
    if crf_override is not None or svt_preset_override is not None:
        preset = TranscodePreset(
            name=preset.name,
            crf=crf_override if crf_override is not None else preset.crf,
            svt_preset=svt_preset_override if svt_preset_override is not None else preset.svt_preset,
            expected_codec=preset.expected_codec,
        )

    if not tools_checked:
        ok, gyroflow_bin = check_tools(quiet=True)
        if not ok:
            return 1

    if not os.path.isfile(src):
        print(f"Error: input file not found: {src}", file=sys.stderr)
        return 1

    out_path = dst or default_output_path(src)

    try:
        analysis = analyze_source(
            src,
            allow_transcoded=allow_transcoded,
            allow_non_bt709=allow_non_bt709,
            drop_rtmd=drop_rtmd,
            keep_rtmd=keep_rtmd,
            warn_cb=lambda msg: print(msg, file=sys.stderr),
        )
    except PreflightError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return exc.exit_code

    ffmpeg_cmd = ["ffmpeg"]
    if overwrite:
        ffmpeg_cmd.append("-y")
    # `-map 0:a?` copies PCM audio when present while safely skipping missing audio (e.g. S&Q clips).
    ffmpeg_cmd.extend(
        [
            "-i",
            src,
            "-map",
            "0:v",
            "-map",
            "0:a?",
            "-c:v",
            "libsvtav1",
            "-preset",
            str(preset.svt_preset),
            "-crf",
            str(preset.crf),
            "-pix_fmt",
            "yuv420p10le",
            "-c:a",
            "copy",
            "-map_metadata",
            "0",
            "-movflags",
            "use_metadata_tags+write_colr",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            out_path,
        ]
    )
    if subprocess.run(ffmpeg_cmd).returncode != 0:
        return 1

    if analysis.rtmd_action == "keep":
        # Copy Sony rtmd timed gyro/telemetry stream skipped by ffmpeg;
        # -keep-utc avoids overwriting track/media timestamps.
        # Docs: https://wiki.gpac.io/MP4Box/mp4box-import-options/
        mp4box_cmd = [
            "MP4Box",
            "-keep-utc",
            "-add",
            f"{src}#{analysis.rtmd_track_id}",
            out_path,
        ]
        if subprocess.run(mp4box_cmd).returncode != 0:
            return 1
    elif analysis.rtmd_action == "none":
        print(f"Warning: no rtmd metadata stream found in {src}", file=sys.stderr)

    copy_nrtm(src, out_path)

    return 0 if verify_output(src, out_path, analysis, preset, gyroflow_bin) else 1


def batch_transcode(
    preset_name: str,
    out_dir: str,
    files: list[str],
    *,
    skip_transcoded: bool = False,
    allow_transcoded: bool = False,
    allow_non_bt709: bool = False,
    drop_rtmd: bool = False,
    keep_rtmd: bool = False,
) -> int:
    """Run a preset sequentially over files with resumable atomic temp outputs."""
    ok, gyroflow_bin = check_tools(quiet=True)
    if not ok:
        return 1

    if drop_rtmd and keep_rtmd:
        print("Error: --drop-rtmd and --keep-rtmd are mutually exclusive.", file=sys.stderr)
        return 1

    out_dir_path = Path(out_dir)
    out_dir_path.mkdir(parents=True, exist_ok=True)

    ok_count = 0
    skipped_count = 0
    failed_files: list[str] = []

    for src in files:
        src_path = Path(src)
        if not src_path.is_file():
            print(f"Skipping missing file: {src}", file=sys.stderr)
            skipped_count += 1
            continue

        out_path = out_dir_path / src_path.with_suffix(".mp4").name
        if src_path.resolve() == out_path.resolve():
            out_path = out_dir_path / src_path.with_suffix(f".{preset_name}.mp4").name

        if out_path.is_file():
            print(f"Skipping existing: {out_path}")
            skipped_count += 1
            continue

        # Keep `.mp4` suffix on temp output so ffmpeg/MP4Box infer the container format.
        tmp_path = out_dir_path / f".tmp.{out_path.name}"
        tmp_path.unlink(missing_ok=True)

        try:
            rc = transcode_file(
                preset_name,
                src,
                str(tmp_path),
                allow_transcoded=allow_transcoded,
                allow_non_bt709=allow_non_bt709,
                drop_rtmd=drop_rtmd,
                keep_rtmd=keep_rtmd,
                gyroflow_bin=gyroflow_bin,
                tools_checked=True,
            )
            if rc == 0:
                os.replace(tmp_path, out_path)
                ok_count += 1
            elif rc == 2 and skip_transcoded:
                print(f"Skipping already-transcoded: {src}")
                skipped_count += 1
            else:
                failed_files.append(src)
                print(f"Warning: {preset_name} failed on {src}", file=sys.stderr)
        finally:
            tmp_path.unlink(missing_ok=True)

    print(f"\n=== batch ({preset_name}) summary ===")
    print(f"Succeeded: {ok_count}")
    print(f"Skipped:   {skipped_count}")
    print(f"Failed:    {len(failed_files)}")
    for f in failed_files:
        print(f"  - {f}", file=sys.stderr)

    return 0 if not failed_files else 1
