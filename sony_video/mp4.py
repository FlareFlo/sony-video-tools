"""Low-level ISOBMFF box parsing, Sony `nrtm`/`rtmd` inspection, and `ffprobe` helpers."""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Iterator

ALLOWED_GAMMA = {"rec709", "s-cinetone", "bt709", "itu-r-bt709"}
ALLOWED_REC709 = {"rec709", "bt709", "itu-r-bt709"}


class PreflightError(Exception):
    """Raised when source media fails validation before transcoding."""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@dataclass(frozen=True)
class SourceAnalysis:
    """Metadata and `rtmd` handling decision extracted from a source MP4."""

    info: dict
    rtmd_track_id: int | None
    expects_imu: bool
    is_prime: bool
    lens_model: str
    rtmd_mbps: float
    rtmd_action: str  # "keep" | "drop" | "none"


def iter_top_boxes(f) -> Iterator[tuple[int, int, bytes]]:
    """Yield (start_offset, size, box_type) for each top-level ISOBMFF box."""
    f.seek(0, os.SEEK_END)
    end = f.tell()
    f.seek(0)
    while f.tell() + 8 <= end:
        start = f.tell()
        size, btype = struct.unpack(">I4s", f.read(8))
        # ISOBMFF (ISO/IEC 14496-12): size == 1 uses a 64-bit largesize; size == 0 runs to EOF.
        if size == 1:
            if f.tell() + 8 > end:
                break
            size = struct.unpack(">Q", f.read(8))[0]
        elif size == 0:
            size = end - start
        if size < 8 or start + size > end:
            break
        yield start, size, btype
        f.seek(start + size)


def find_nrtm_meta(path: str) -> bytes | None:
    """Return raw bytes of the file-level Sony `nrtm` `meta` box, or None if absent."""
    with open(path, "rb") as f:
        for start, size, btype in iter_top_boxes(f):
            if btype == b"meta":
                f.seek(start)
                data = f.read(size)
                if b"nrtm" in data[:64]:
                    return data
    return None


def parse_nrtm_xml(nrtm_data: bytes | None) -> ET.Element | None:
    """Parse the `<NonRealTimeMeta>` XML element from a raw `nrtm` `meta` box."""
    if not nrtm_data:
        return None
    i = nrtm_data.find(b"<NonRealTimeMeta")
    j = nrtm_data.find(b"</NonRealTimeMeta>", i) if i != -1 else -1
    if i == -1 or j == -1:
        return None
    return ET.fromstring(nrtm_data[i : j + len(b"</NonRealTimeMeta>")])


def nrtm_lens_info(nrtm_data: bytes | None) -> tuple[str, bool]:
    """Return (lens_model, is_prime) parsed from `<Lens modelName=...>` in `nrtm` XML."""
    root = parse_nrtm_xml(nrtm_data)
    if root is None:
        return "", False
    for el in root.iter():
        if el.tag.endswith("Lens"):
            model = el.attrib.get("modelName", "").strip()
            if not model:
                return "", False
            has_focal = bool(re.search(r"\d+\s*mm", model, re.I))
            is_zoom = bool(re.search(r"\d+\s*-\s*\d+\s*mm", model, re.I))
            return model, (has_focal and not is_zoom)
    return "", False


def nrtm_expects_imu(nrtm_data: bytes | None) -> bool:
    """Return False if `nrtm` explicitly marks Gyroscope/Accelerometer as `none`."""
    root = parse_nrtm_xml(nrtm_data)
    if root is None:
        return True
    statuses = []
    for table in root.iter():
        if table.tag.endswith("ChangeTable") and table.attrib.get("name") in (
            "Gyroscope",
            "Accelerometor",
        ):
            for ev in table:
                if ev.tag.endswith("Event") and "status" in ev.attrib:
                    statuses.append(ev.attrib["status"].lower())
    return any(st != "none" for st in statuses) if statuses else True


def probe_media(path: str) -> dict:
    """Run ffprobe and return parsed format + streams JSON."""
    out = subprocess.check_output(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path]
    )
    return json.loads(out)


def stream_by_type(info: dict, codec_type: str, tag: str | None = None) -> dict | None:
    """Find the first stream matching codec_type and optional codec_tag_string."""
    for s in info.get("streams", []):
        if s.get("codec_type") == codec_type and (tag is None or s.get("codec_tag_string") == tag):
            return s
    return None


def video_frame_count(info: dict) -> int:
    """Return total video frame count from ffprobe info, or 0 if unavailable."""
    v = stream_by_type(info, "video")
    if not v:
        return 0
    nb = v.get("nb_frames")
    if nb and str(nb).isdigit():
        return int(nb)
    dur = v.get("duration") or info.get("format", {}).get("duration")
    rate = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
    try:
        num, den = rate.split("/")
        fps = float(num) / float(den) if float(den) else 0.0
        return max(0, round(float(dur) * fps)) if dur and fps else 0
    except (ValueError, ZeroDivisionError):
        return 0


def is_already_transcoded(info: dict, video_stream: dict) -> str | None:
    """Return a reason string if input looks already transcoded, else None."""
    codec = video_stream.get("codec_name", "")
    if codec == "av1":
        return f"video is already {codec}"
    fmt_enc = info.get("format", {}).get("tags", {}).get("encoder", "")
    vid_enc = video_stream.get("tags", {}).get("encoder", "")
    if fmt_enc.startswith("Lavf") or vid_enc.startswith("Lavc"):
        return f"Lavf/Lavc encoder tag detected ({vid_enc or fmt_enc})"
    return None


def validate_bt709_or_scinetone(video_stream: dict, nrtm_data: bytes | None) -> None:
    """Reject non-BT.709 / non-S-Cinetone footage (e.g. S-Log3, HLG) before encoding."""
    c_prim = video_stream.get("color_primaries", "unknown")
    c_trc = video_stream.get("color_transfer", "unknown")
    c_spc = video_stream.get("color_space", "unknown")
    if any(val != "bt709" for val in (c_prim, c_trc, c_spc)):
        raise PreflightError(f"refusing non-BT.709 video ({c_prim}/{c_trc}/{c_spc})")

    # Sony S-Log3 clips often still tag CodingEquations=rec709 in the MP4 wrapper,
    # so also verify CaptureGammaEquation/CaptureColorPrimaries in the nrtm XML.
    root = parse_nrtm_xml(nrtm_data)
    if root is not None:
        items = {
            el.attrib.get("name"): el.attrib.get("value", "").lower()
            for el in root.iter()
            if el.tag.endswith("Item") and "name" in el.attrib
        }
        gamma = items.get("CaptureGammaEquation")
        prim = items.get("CaptureColorPrimaries")
        eq = items.get("CodingEquations")
        if (
            (gamma and gamma not in ALLOWED_GAMMA)
            or (prim and prim not in ALLOWED_REC709)
            or (eq and eq not in ALLOWED_REC709)
        ):
            raise PreflightError(
                f"refusing non-BT.709/S-Cinetone Sony profile "
                f"(gamma={gamma}, primaries={prim}, coding={eq})"
            )


def analyze_source(
    src: str,
    *,
    allow_transcoded: bool = False,
    allow_non_bt709: bool = False,
    drop_rtmd: bool = False,
    keep_rtmd: bool = False,
    warn_cb=None,
) -> SourceAnalysis:
    """Inspect source MP4 and validate color, transcoded state, and rtmd policy."""
    if drop_rtmd and keep_rtmd:
        raise PreflightError("--drop-rtmd and --keep-rtmd are mutually exclusive.")

    info = probe_media(src)
    v = stream_by_type(info, "video")
    if not v:
        raise PreflightError("no video stream found")

    if not allow_transcoded:
        reason = is_already_transcoded(info, v)
        if reason:
            raise PreflightError(
                f"refusing already-transcoded media ({reason}). "
                f"Pass --allow-transcoded to re-encode or --skip-transcoded in batch.",
                exit_code=2,
            )

    nrtm_data = find_nrtm_meta(src)
    if not allow_non_bt709:
        validate_bt709_or_scinetone(v, nrtm_data)

    rtmd = stream_by_type(info, "data", "rtmd")
    rtmd_track_id = int(rtmd["id"], 0) if (rtmd and rtmd.get("id")) else None
    expects_imu = rtmd is not None and nrtm_expects_imu(nrtm_data)
    lens_model, is_prime = nrtm_lens_info(nrtm_data)
    rtmd_mbps = int(rtmd.get("bit_rate", 0)) / 1e6 if rtmd else 0.0

    if rtmd_track_id is None:
        rtmd_action = "none"
    elif expects_imu:
        if drop_rtmd:
            raise PreflightError(
                f"refusing --drop-rtmd because source contains IMU stabilization data "
                f"(rtmd is {rtmd_mbps:.1f} Mbps). Omit --drop-rtmd or pass --keep-rtmd."
            )
        rtmd_action = "keep"
    elif is_prime:
        if drop_rtmd:
            rtmd_action = "drop"
        elif keep_rtmd:
            rtmd_action = "keep"
        else:
            raise PreflightError(
                f"source has no IMU stabilization data and uses a prime lens "
                f"({lens_model}; rtmd is {rtmd_mbps:.1f} Mbps).\n"
                f"Pass --drop-rtmd to discard rtmd (keeps nrtm XML/lens model, drops per-frame "
                f"exposure/focus/timecode) or --keep-rtmd to keep it."
            )
    else:
        if drop_rtmd and warn_cb:
            label = lens_model or "unknown lens"
            warn_cb(
                f"Note: keeping rtmd ({rtmd_mbps:.1f} Mbps) because lens is not detected as prime ({label})."
            )
        rtmd_action = "keep"

    return SourceAnalysis(
        info=info,
        rtmd_track_id=rtmd_track_id,
        expects_imu=expects_imu,
        is_prime=is_prime,
        lens_model=lens_model,
        rtmd_mbps=rtmd_mbps,
        rtmd_action=rtmd_action,
    )


def copy_nrtm(src: str, dst: str) -> None:
    """Append Sony's self-contained `nrtm` `meta` box from src to dst if missing.

    MP4Box -add skips file-level meta boxes, and -add-item writes items to `mdat` (infe v2)
    instead of `idat` (infe v0), causing Gyroflow/telemetry-parser to drop lens breathing
    (or reject the file altogether if `nrtm` is missing). Appending at EOF is safe because
    `nrtm` stores its item in an internal `idat` box (base_offset=0) with no file offsets.
    Docs: https://docs.gyroflow.xyz/app/getting-started/supported-cameras/sony
          https://github.com/AdrianEddy/telemetry-parser
    """
    nrtm_meta = find_nrtm_meta(src)
    if nrtm_meta is not None and find_nrtm_meta(dst) is None:
        with open(dst, "r+b") as f:
            f.seek(0, os.SEEK_END)
            f.write(nrtm_meta)
