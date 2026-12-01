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

    ffmpeg -i "$file" \
      -map 0:v -map 0:a \
      -c:v libsvtav1 -preset 4 -crf 24 -pix_fmt yuv420p10le \
      -c:a copy \
      -map_metadata 0 -movflags use_metadata_tags+write_colr \
      -color_primaries bt709 -color_trc bt709 -colorspace bt709 \
      "$output_video"
    # Copy track #3 (Sony rtmd timed gyro/telemetry stream) skipped by ffmpeg;
    # -keep-utc avoids overwriting track/media timestamps.
    # Docs: https://wiki.gpac.io/MP4Box/mp4box-import-options/
    and MP4Box -keep-utc -add "$file#3" "$output_video"
    # Copy Sony's file-level `nrtm` `meta` box (NonRealTimeMeta XML + `idat` "Lens profile" / LPIF).
    # MP4Box -add skips file-level meta boxes, and -add-item writes items to `mdat` (infe v2)
    # instead of `idat` (infe v0), causing Gyroflow/telemetry-parser to drop lens breathing
    # (or reject the file altogether if `nrtm` is missing).
    # Docs: https://docs.gyroflow.xyz/app/getting-started/supported-cameras/sony
    #       https://github.com/AdrianEddy/telemetry-parser
    and python3 -c '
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
end
