function 4k60 --description "Transcode Sony 4k60 video to 10-bit AV1 while preserving rtmd and nrtm metadata"
    if set -q argv[1]
        set -f file "$argv[1]"
        if set -q argv[2]
            set -f output_video "$argv[2]"
        else
            set -f output_video (path change-extension .av1.mp4 -- "$file")
        end
    else if not set -q file; or test -z "$file"
        echo "Usage: 4k60 <input> [output]" >&2
        return 1
    else if not set -q output_video; or test -z "$output_video"
        set -f output_video (path change-extension .av1.mp4 -- "$file")
    end

    if not test -f "$file"
        echo "Error: input file not found: $file" >&2
        return 1
    end

    set -l rtmd_track_id ""
    for line in (ffprobe -v quiet -select_streams d -show_entries stream=id,codec_tag_string -of csv=p=0 "$file")
        set -l parts (string split "," -- "$line")
        if test "$parts[1]" = rtmd; and test -n "$parts[2]"
            set rtmd_track_id (printf '%d' "$parts[2]")
            break
        end
    end

    ffmpeg -i "$file" \
      -map 0:v -map 0:a \
      -c:v libsvtav1 -preset 4 -crf 24 -pix_fmt yuv420p10le \
      -c:a copy \
      -map_metadata 0 -movflags use_metadata_tags+write_colr \
      -color_primaries bt709 -color_trc bt709 -colorspace bt709 \
      "$output_video"
    or return $status

    if test -n "$rtmd_track_id"
        # Copy Sony rtmd timed gyro/telemetry stream skipped by ffmpeg;
        # -keep-utc avoids overwriting track/media timestamps.
        # Docs: https://wiki.gpac.io/MP4Box/mp4box-import-options/
        MP4Box -keep-utc -add "$file#$rtmd_track_id" "$output_video"
        or return $status
    else
        echo "Warning: no rtmd metadata stream found in $file" >&2
    end

    # Copy Sony's file-level `nrtm` `meta` box (NonRealTimeMeta XML + `idat` "Lens profile" / LPIF).
    # MP4Box -add skips file-level meta boxes, and -add-item writes items to `mdat` (infe v2)
    # instead of `idat` (infe v0), causing Gyroflow/telemetry-parser to drop lens breathing
    # (or reject the file altogether if `nrtm` is missing).
    # Docs: https://docs.gyroflow.xyz/app/getting-started/supported-cameras/sony
    #       https://github.com/AdrianEddy/telemetry-parser
    python3 -c '
import os, struct, sys

def iter_top_boxes(f):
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

src, dst = sys.argv[1], sys.argv[2]
nrtm_meta = None
with open(src, "rb") as f:
    for start, size, btype in iter_top_boxes(f):
        if btype == b"meta":
            f.seek(start)
            data = f.read(size)
            if b"nrtm" in data[:64]:
                nrtm_meta = data
                break

# Safe to append at EOF: `nrtm` stores its item in an internal `idat` box (base_offset=0),
# so it has no external file offsets and preserves existing moov/mdat offsets.
if nrtm_meta is not None:
    with open(dst, "r+b") as f:
        has_nrtm = False
        for start, size, btype in iter_top_boxes(f):
            if btype == b"meta":
                f.seek(start)
                if b"nrtm" in f.read(min(size, 64)):
                    has_nrtm = True
                    break
        if not has_nrtm:
            f.seek(0, os.SEEK_END)
            f.write(nrtm_meta)
' "$file" "$output_video"
    or return $status

    # Optional quick Gyroflow check (~0.2s) if gyroflow CLI is available.
    set -l gyroflow_bin ""
    if set -q GYROFLOW_BIN; and test -x "$GYROFLOW_BIN"
        set gyroflow_bin "$GYROFLOW_BIN"
    else if command -q gyroflow
        set gyroflow_bin (command -s gyroflow)
    else if test -x "$HOME/Desktop/Gyroflow/gyroflow"
        set gyroflow_bin "$HOME/Desktop/Gyroflow/gyroflow"
    end

    set -l gf_json ""
    set -l gf_status "skipped"
    if test -n "$gyroflow_bin"
        set gf_json (mktemp --suffix=.json)
        if "$gyroflow_bin" --export-metadata "3:$gf_json" "$output_video" >/dev/null 2>&1
            set gf_status "ok"
        else
            set gf_status "error"
        end
    end

    python3 -c '
import json, os, struct, subprocess, sys

def probe(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path]
    )
    return json.loads(out)

def has_nrtm_box(path):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        end = f.tell()
        f.seek(0)
        while f.tell() + 8 <= end:
            start = f.tell()
            size, btype = struct.unpack(">I4s", f.read(8))
            if size == 1:
                size = struct.unpack(">Q", f.read(8))[0]
            elif size == 0:
                size = end - start
            if size < 8 or start + size > end:
                break
            if btype == b"meta":
                f.seek(start)
                if b"nrtm" in f.read(min(size, 64)):
                    return True
            f.seek(start + size)
    return False

def stream_by_type(info, ctype, tag=None):
    for s in info.get("streams", []):
        if s.get("codec_type") == ctype and (tag is None or s.get("codec_tag_string") == tag):
            return s
    return None

src, dst, gf_json, gf_status = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
src_info, dst_info = probe(src), probe(dst)
src_size, dst_size = os.path.getsize(src), os.path.getsize(dst)
src_bps = int(src_info["format"].get("bit_rate", 0))
dst_bps = int(dst_info["format"].get("bit_rate", 0))

src_v, dst_v = stream_by_type(src_info, "video"), stream_by_type(dst_info, "video")
dst_a = stream_by_type(dst_info, "audio")
src_r, dst_r = stream_by_type(src_info, "data", "rtmd"), stream_by_type(dst_info, "data", "rtmd")
src_nrtm, dst_nrtm = has_nrtm_box(src), has_nrtm_box(dst)

v_src_frames = src_v.get("nb_frames") if src_v else None
v_dst_frames = dst_v.get("nb_frames") if dst_v else None
r_src_frames = src_r.get("nb_frames") if src_r else None
r_dst_frames = dst_r.get("nb_frames") if dst_r else None

errors = []
if not dst_v or dst_v.get("codec_name") != "av1":
    errors.append("missing AV1 video stream")
elif src_v and v_dst_frames != v_src_frames:
    errors.append(f"video frame mismatch ({v_dst_frames} != {v_src_frames})")

if src_r:
    if not dst_r:
        errors.append("missing rtmd stream")
    elif r_dst_frames != r_src_frames:
        errors.append(f"rtmd sample mismatch ({r_dst_frames} != {r_src_frames})")
if src_nrtm and not dst_nrtm:
    errors.append("missing nrtm meta box")

gf_detail = gf_status
if gf_status == "ok":
    try:
        with open(gf_json) as f:
            frames = json.load(f)
        has_imu = any(
            fr.get("org_acc") != [0.0, 0.0, 0.0] or fr.get("org_gyro") != [0.0, 0.0, 0.0]
            for fr in frames
        )
        if not frames or not has_imu:
            gf_detail = "no IMU data detected"
            if src_r:
                errors.append("Gyroflow did not detect IMU data")
        else:
            gf_detail = f"ok ({len(frames)} frames, IMU + lens data)"
    except Exception as exc:
        gf_detail = f"parse error ({exc})"
        errors.append(f"Gyroflow metadata check failed: {exc}")
elif gf_status == "error":
    errors.append("Gyroflow CLI returned an error")

saved_pct = (1.0 - dst_size / src_size) * 100.0 if src_size else 0.0
print(f"\n=== 4k60 summary: {dst} ===")
print(f"Size:     {src_size / 1e6:.1f} MB -> {dst_size / 1e6:.1f} MB (-{saved_pct:.1f}%)")
print(f"Bitrate:  {src_bps / 1e6:.1f} Mbps -> {dst_bps / 1e6:.1f} Mbps")
v_frames = v_dst_frames or "?"
v_codec = dst_v.get("codec_name", "none") if dst_v else "none"
a_codec = dst_a.get("codec_name", "none") if dst_a else "none"
print(f"Video:    {v_codec} ({v_frames} frames)")
print(f"Audio:    {a_codec}")
r_frames = r_dst_frames or "?"
rtmd_str = f"{r_frames} samples" if dst_r else "none"
nrtm_str = "ok" if dst_nrtm else "missing"
print(f"Metadata: rtmd ({rtmd_str}), nrtm ({nrtm_str})")
print(f"Gyroflow: {gf_detail}")

if errors:
    print("Sanity check FAILED: " + "; ".join(errors), file=sys.stderr)
    sys.exit(1)
' "$file" "$output_video" "$gf_json" "$gf_status"
    set -l check_status $status
    if test -n "$gf_json"
        rm -f -- "$gf_json"
    end
    return $check_status
end
