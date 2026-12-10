# sony-video-tools

Fish helper functions for Sony camera video processing.

## Dependencies

- `fish`
- `ffmpeg` (with `libsvtav1`)
- `MP4Box` (`gpac`)
- `python3`

## Setup (Fish)

Register the repository's `functions/` directory in your fish `conf.d` so new and edited functions are autoloaded automatically:

```fish
./install.fish
```

To remove it later:

```fish
./install.fish --uninstall
```

Alternatively, install via [Fisher](https://github.com/jorgebucaran/fisher):

```fish
fisher install /path/to/sony-video-tools
```

## Functions

### `4k60`

Transcodes a Sony 4k60 BT.709/S-Cinetone video to 10-bit AV1 (`libsvtav1 -preset 4 -crf 24`) while keeping PCM audio (if present), copying the `rtmd` track via `MP4Box`, preserving the `nrtm` `meta` box, and running post-transcode sanity checks (with optional `gyroflow` CLI verification via `PATH`, `~/Desktop/Gyroflow/gyroflow`, or `$GYROFLOW_BIN`). Defaults to `<input-stem>.av1.mp4` if no output path is given.

```fish
4k60 samples/4k60.MP4
# or specify an output path:
4k60 samples/4k60.MP4 output_av1.mp4
```

### `4k120`

Same pipeline as `4k60`, tuned for higher-bitrate 4k120 footage (`-crf 34`) to keep file sizes compact. When a clip has no IMU data and uses a prime lens, it fails before transcoding and asks you to explicitly pass `--drop-rtmd` (saves `rtmd` space while keeping `nrtm` XML/lens metadata) or `--keep-rtmd`.

```fish
4k120 --drop-rtmd samples/4k120.MP4
4k120 --keep-rtmd samples/4k120.MP4
```

### `sony_batch`

Runs any single-file preset sequentially over multiple clips into an output directory, skipping existing outputs (resumable) and writing via `.tmp.*.mp4` so interrupted/rejected encodes don't leave broken files. Supports `--skip-transcoded`, `--allow-transcoded`, and `--drop-rtmd` / `--keep-rtmd`.

```fish
sony_batch 4k60 ./archive samples/*.MP4
sony_batch --skip-transcoded 4k60 ./archive mixed_folder/*.mp4
```

### `sony_preflight`

Checks that `ffmpeg` (with `libsvtav1`), `ffprobe`, `MP4Box`, `python3`, and optional `gyroflow` are installed and ready.

```fish
sony_preflight
```
