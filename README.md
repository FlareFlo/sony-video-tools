# sony-video-tools

Archival 10-bit AV1 transcoding CLI for Sony camera MP4s (`ffmpeg` + `MP4Box`), preserving `rtmd` timed telemetry and Sony's file-level `nrtm` `meta` box (`NonRealTimeMeta` XML + `LPIF` lens profile) for Gyroflow and EXIF tools.

## Dependencies

- `python3` (>= 3.10, stdlib only)
- `ffmpeg` (with `libsvtav1`) & `ffprobe`
- `MP4Box` (`gpac`)
- `gyroflow` (optional, for automated post-transcode IMU verification via `$GYROFLOW_BIN`, `PATH`, or `~/Desktop/Gyroflow/gyroflow`)

## Setup

Run directly from the repository with `./sony-video`, or install into your user environment:

```bash
# Symlink into ~/.local/bin (ensure ~/.local/bin is in PATH)
mkdir -p ~/.local/bin
ln -sf "$(pwd)/sony-video" ~/.local/bin/sony-video

# Or install editable via pipx
pipx install -e .
```

## Usage

### Preflight tool check

```bash
sony-video preflight
```

### Single-file transcode (`4k60` / `4k120`)

- `4k60`: `libsvtav1 -preset 4 -crf 24 -pix_fmt yuv420p10le`, lossless PCM audio (`-map 0:a?`), `bt709` tags, copies `rtmd` + `nrtm`.
- `4k120`: same pipeline with `-crf 34` for compact 4k120 storage.

```bash
sony-video transcode 4k60 samples/4k60.MP4
sony-video transcode 4k60 samples/4k60.MP4 output_av1.mp4

# 4k120 with no IMU + prime lens requires an explicit rtmd choice:
sony-video transcode 4k120 --drop-rtmd samples/4k120.MP4
sony-video transcode 4k120 --keep-rtmd samples/4k120.MP4
```

### Batch transcode

Runs sequentially with resumable skipping and atomic `.tmp.*.mp4` writes:

```bash
sony-video batch 4k60 ./archive samples/*.MP4
sony-video batch 4k120 --drop-rtmd --skip-transcoded ./archive folder/*.MP4
```

### Safety guards

- **BT.709 / S-Cinetone only**: Rejects S-Log3, HLG, or non-BT.709 clips before encoding unless `--allow-non-bt709` is passed.
- **No accidental re-encoding**: Rejects already-transcoded inputs (`av1` / `Lavf`/`Lavc`) unless `--allow-transcoded` (or `--skip-transcoded` in `batch`) is passed.
- **Explicit `rtmd` handling on no-IMU primes**: Refuses to silently drop or keep 28+ Mbps `rtmd` on no-IMU prime clips without `--drop-rtmd` or `--keep-rtmd`, and refuses `--drop-rtmd` on clips with IMU data.

## Tests

```bash
python3 -m unittest discover -s tests
```
