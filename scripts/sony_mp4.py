#!/usr/bin/env python3
"""Sony MP4 metadata inspection, nrtm preservation, and post-transcode verification."""

import argparse
import json
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

ALLOWED_GAMMA = {"rec709", "s-cinetone", "bt709", "itu-r-bt709"}
ALLOWED_REC709 = {"rec709", "bt709", "itu-r-bt709"}


def iter_top_boxes(f):
    """Yield (start_offset, size, box_type) for each top-level ISOBMFF box."""
    f.seek(0, os.SEEK_END)
    end = f.tell()
    f.seek(0)
    while f.tell() + 8 <= end:
        start = f.tell()
        size, btype = struct.unpack(">I4s", f.read(8))
        # ISOBMFF (ISO/IEC 14496-12): size == 1 uses a 64-bit largesize; size == 0 runs to EOF.
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
        elif size == 0:
            size = end - start
        if size < 8 or start + size > end:
            break
        yield start, size, btype
        f.seek(start + size)


def find_nrtm_meta(path):
    """Return raw bytes of the file-level Sony `nrtm` `meta` box, or None if absent."""
    with open(path, "rb") as f:
        for start, size, btype in iter_top_boxes(f):
            if btype == b"meta":
                f.seek(start)
                data = f.read(size)
                if b"nrtm" in data[:64]:
                    return data
    return None


def parse_nrtm_xml(nrtm_data):
    """Parse the `<NonRealTimeMeta>` XML element from a raw `nrtm` `meta` box."""
    if not nrtm_data:
        return None
    i = nrtm_data.find(b"<NonRealTimeMeta")
    j = nrtm_data.find(b"</NonRealTimeMeta>", i) if i != -1 else -1
    if i == -1 or j == -1:
        return None
    return ET.fromstring(nrtm_data[i : j + len(b"</NonRealTimeMeta>")])


def nrtm_lens_info(nrtm_data):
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


def nrtm_expects_imu(nrtm_data):
    """Return False if `nrtm` explicitly marks Gyroscope/Accelerometer as `none`."""
    root = parse_nrtm_xml(nrtm_data)
    if root is None:
        return True
    statuses = []
    for table in root.iter():
        if table.tag.endswith("ChangeTable") and table.attrib.get("name") in ("Gyroscope", "Accelerometor"):
            for ev in table:
                if ev.tag.endswith("Event") and "status" in ev.attrib:
                    statuses.append(ev.attrib["status"].lower())
    return any(st != "none" for st in statuses) if statuses else True


def probe_media(path):
    """Run ffprobe and return parsed format + streams JSON."""
    out = subprocess.check_output(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path]
    )
    return json.loads(out)


def stream_by_type(info, codec_type, tag=None):
    """Find the first stream matching codec_type and optional codec_tag_string."""
    for s in info.get("streams", []):
        if s.get("codec_type") == codec_type and (tag is None or s.get("codec_tag_string") == tag):
            return s
    return None


def is_already_transcoded(info, video_stream):
    """Return a reason string if input looks already transcoded, else None."""
    codec = video_stream.get("codec_name", "")
    if codec == "av1":
        return f"video is already {codec}"
    fmt_enc = info.get("format", {}).get("tags", {}).get("encoder", "")
    vid_enc = video_stream.get("tags", {}).get("encoder", "")
    if fmt_enc.startswith("Lavf") or vid_enc.startswith("Lavc"):
        return f"Lavf/Lavc encoder tag detected ({vid_enc or fmt_enc})"
    return None


def cmd_preflight(args):
    """Validate source media, BT.709/S-Cinetone color, and output rtmd ID + IMU flag."""
    info = probe_media(args.src)
    v = stream_by_type(info, "video")
    if not v:
        print("Error: no video stream found", file=sys.stderr)
        return 1

    if not args.allow_transcoded:
        reason = is_already_transcoded(info, v)
        if reason:
            print(
                f"Error: refusing already-transcoded media ({reason}). "
                f"Pass --allow-transcoded to re-encode or --skip-transcoded in sony_batch.",
                file=sys.stderr,
            )
            return 2

    nrtm_data = find_nrtm_meta(args.src)

    if not args.allow_non_bt709:
        c_prim = v.get("color_primaries", "unknown")
        c_trc = v.get("color_transfer", "unknown")
        c_spc = v.get("color_space", "unknown")
        if any(val != "bt709" for val in (c_prim, c_trc, c_spc)):
            print(f"Error: refusing non-BT.709 video ({c_prim}/{c_trc}/{c_spc})", file=sys.stderr)
            return 1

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
                print(
                    f"Error: refusing non-BT.709/S-Cinetone Sony profile "
                    f"(gamma={gamma}, primaries={prim}, coding={eq})",
                    file=sys.stderr,
                )
                return 1

    rtmd = stream_by_type(info, "data", "rtmd")
    rtmd_id = str(int(rtmd["id"], 0)) if (rtmd and rtmd.get("id")) else "none"
    expects_imu = rtmd is not None and nrtm_expects_imu(nrtm_data)
    lens_model, is_prime = nrtm_lens_info(nrtm_data)
    rtmd_mbps = f"{int(rtmd.get('bit_rate', 0)) / 1e6:.1f}" if rtmd else "0.0"

    if args.drop_rtmd and args.keep_rtmd:
        print("Error: --drop-rtmd and --keep-rtmd are mutually exclusive.", file=sys.stderr)
        return 1

    if rtmd_id == "none":
        rtmd_action = "none"
    elif expects_imu:
        if args.drop_rtmd:
            print(
                f"Error: refusing --drop-rtmd because source contains IMU stabilization data "
                f"(rtmd is {rtmd_mbps} Mbps). Omit --drop-rtmd or pass --keep-rtmd.",
                file=sys.stderr,
            )
            return 1
        rtmd_action = "keep"
    elif is_prime:
        if args.drop_rtmd:
            rtmd_action = "drop"
        elif args.keep_rtmd:
            rtmd_action = "keep"
        else:
            print(
                f"Error: source has no IMU stabilization data and uses a prime lens "
                f"({lens_model}; rtmd is {rtmd_mbps} Mbps).\n"
                f"Pass --drop-rtmd to discard rtmd (keeps nrtm XML/lens model, drops per-frame "
                f"exposure/focus/timecode) or --keep-rtmd to keep it.",
                file=sys.stderr,
            )
            return 1
    else:
        if args.drop_rtmd:
            label = lens_model or "unknown lens"
            print(
                f"Note: keeping rtmd ({rtmd_mbps} Mbps) because lens is not detected as prime ({label}).",
                file=sys.stderr,
            )
        rtmd_action = "keep"

    print(rtmd_id)
    print("1" if expects_imu else "0")
    print(rtmd_action)
    return 0


def cmd_copy_nrtm(args):
    """Append Sony's self-contained `nrtm` `meta` box from src to dst if missing.

    MP4Box -add skips file-level meta boxes, and -add-item writes items to `mdat` (infe v2)
    instead of `idat` (infe v0), causing Gyroflow/telemetry-parser to drop lens breathing
    (or reject the file altogether if `nrtm` is missing). Appending at EOF is safe because
    `nrtm` stores its item in an internal `idat` box (base_offset=0) with no file offsets.
    Docs: https://docs.gyroflow.xyz/app/getting-started/supported-cameras/sony
          https://github.com/AdrianEddy/telemetry-parser
    """
    nrtm_meta = find_nrtm_meta(args.src)
    if nrtm_meta is not None and find_nrtm_meta(args.dst) is None:
        with open(args.dst, "r+b") as f:
            f.seek(0, os.SEEK_END)
            f.write(nrtm_meta)
    return 0


def cmd_verify(args):
    """Run post-transcode stream/metadata/Gyroflow sanity checks and print summary."""
    src_info, dst_info = probe_media(args.src), probe_media(args.dst)
    src_size, dst_size = os.path.getsize(args.src), os.path.getsize(args.dst)
    src_bps = int(src_info["format"].get("bit_rate", 0))
    dst_bps = int(dst_info["format"].get("bit_rate", 0))

    src_v, dst_v = stream_by_type(src_info, "video"), stream_by_type(dst_info, "video")
    dst_a = stream_by_type(dst_info, "audio")
    src_r, dst_r = stream_by_type(src_info, "data", "rtmd"), stream_by_type(dst_info, "data", "rtmd")
    src_nrtm_data = find_nrtm_meta(args.src)
    src_nrtm, dst_nrtm = src_nrtm_data is not None, find_nrtm_meta(args.dst) is not None

    v_src_frames = src_v.get("nb_frames") if src_v else None
    v_dst_frames = dst_v.get("nb_frames") if dst_v else None
    r_src_frames = src_r.get("nb_frames") if src_r else None
    r_dst_frames = dst_r.get("nb_frames") if dst_r else None

    errors = []
    if not dst_v or dst_v.get("codec_name") != args.expected_codec:
        errors.append(f"missing {args.expected_codec} video stream")
    elif src_v and v_dst_frames != v_src_frames:
        errors.append(f"video frame mismatch ({v_dst_frames} != {v_src_frames})")

    if src_r and not args.rtmd_dropped:
        if not dst_r:
            errors.append("missing rtmd stream")
        elif r_dst_frames != r_src_frames:
            errors.append(f"rtmd sample mismatch ({r_dst_frames} != {src_r.get('nb_frames')})")
    if src_nrtm and not dst_nrtm:
        errors.append("missing nrtm meta box")

    gf_detail = args.gf_status
    if args.gf_status == "ok":
        try:
            with open(args.gf_json) as f:
                frames = json.load(f)
            has_imu = any(
                fr.get("org_acc") != [0.0, 0.0, 0.0] or fr.get("org_gyro") != [0.0, 0.0, 0.0]
                for fr in frames
            )
            expects_imu = bool(src_r) and nrtm_expects_imu(src_nrtm_data)
            if not frames:
                gf_detail = "no frame metadata"
                errors.append("Gyroflow returned empty metadata")
            elif expects_imu and not has_imu:
                gf_detail = "no IMU data detected"
                errors.append("Gyroflow did not detect IMU data")
            elif has_imu:
                gf_detail = f"ok ({len(frames)} frames, IMU + lens data)"
            else:
                gf_detail = f"ok ({len(frames)} frames, lens metadata; no IMU in source)"
        except Exception as exc:
            gf_detail = f"parse error ({exc})"
            errors.append(f"Gyroflow metadata check failed: {exc}")
    elif args.gf_status == "no-imu":
        gf_detail = "skipped (no IMU in source)"
    elif args.gf_status == "error":
        errors.append("Gyroflow CLI returned an error")

    saved_pct = (1.0 - dst_size / src_size) * 100.0 if src_size else 0.0
    print(f"\n=== {args.label} summary: {args.dst} ===")
    print(f"Size:     {src_size / 1e6:.1f} MB -> {dst_size / 1e6:.1f} MB (-{saved_pct:.1f}%)")
    print(f"Bitrate:  {src_bps / 1e6:.1f} Mbps -> {dst_bps / 1e6:.1f} Mbps")
    v_frames = v_dst_frames or "?"
    v_codec = dst_v.get("codec_name", "none") if dst_v else "none"
    a_codec = dst_a.get("codec_name", "none") if dst_a else "none"
    print(f"Video:    {v_codec} ({v_frames} frames)")
    print(f"Audio:    {a_codec}")
    r_frames = r_dst_frames or "?"
    if args.rtmd_dropped and not dst_r:
        rtmd_str = "dropped"
    else:
        rtmd_str = f"{r_frames} samples" if dst_r else "none"
    nrtm_str = "ok" if dst_nrtm else "missing"
    print(f"Metadata: rtmd ({rtmd_str}), nrtm ({nrtm_str})")
    print(f"Gyroflow: {gf_detail}")

    if errors:
        print("Sanity check FAILED: " + "; ".join(errors), file=sys.stderr)
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description="Sony MP4 metadata and verification helpers.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("preflight")
    p_pre.add_argument("src")
    p_pre.add_argument("--allow-non-bt709", action="store_true")
    p_pre.add_argument("--allow-transcoded", action="store_true")
    p_pre.add_argument("--drop-rtmd", action="store_true")
    p_pre.add_argument("--keep-rtmd", action="store_true")
    p_pre.set_defaults(func=cmd_preflight)

    p_copy = sub.add_parser("copy-nrtm")
    p_copy.add_argument("src")
    p_copy.add_argument("dst")
    p_copy.set_defaults(func=cmd_copy_nrtm)

    p_ver = sub.add_parser("verify")
    p_ver.add_argument("src")
    p_ver.add_argument("dst")
    p_ver.add_argument("--expected-codec", default="av1")
    p_ver.add_argument("--label", default="4k60")
    p_ver.add_argument("--gf-json", default="")
    p_ver.add_argument("--gf-status", default="skipped")
    p_ver.add_argument("--rtmd-dropped", action="store_true")
    p_ver.set_defaults(func=cmd_verify)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
