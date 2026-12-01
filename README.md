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

Transcodes a Sony 4k60 video to 10-bit AV1 (`libsvtav1`) while keeping PCM audio, using `MP4Box` to copy the `rtmd` track, preserving the `nrtm` `meta` box, and running fast post-transcode sanity checks (with optional `gyroflow` CLI verification via `PATH`, `~/Desktop/Gyroflow/gyroflow`, or `$GYROFLOW_BIN`). Defaults to `<input-stem>.av1.mp4` if no output path is given.

```fish
4k60 samples/C0223.MP4
# or specify an output path:
4k60 samples/C0223.MP4 output_av1.mp4
```

### `sony_batch`

Runs any single-file preset sequentially over multiple clips into an output directory, skipping existing outputs (resumable) and writing via `.tmp.*.mp4` so interrupted/rejected encodes don't leave broken files.

```fish
sony_batch 4k60 ./archive samples/*.MP4
```

### `sony_preflight`

Checks that `ffmpeg` (with `libsvtav1`), `ffprobe`, `MP4Box`, `python3`, and optional `gyroflow` are installed and ready.

```fish
sony_preflight
```
