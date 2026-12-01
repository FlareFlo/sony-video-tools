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

    set -l repo_dir (path dirname -- (path dirname -- (functions --details 4k60)))
    set -l sony_mp4 "$repo_dir/scripts/sony_mp4.py"
    if not test -f "$sony_mp4"
        echo "Error: helper script not found: $sony_mp4" >&2
        return 1
    end

    set -l rtmd_track_id (python3 "$sony_mp4" preflight "$file")
    or return $status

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

    python3 "$sony_mp4" copy-nrtm "$file" "$output_video"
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

    python3 "$sony_mp4" verify "$file" "$output_video" \
      --expected-codec av1 --label 4k60 --gf-json "$gf_json" --gf-status "$gf_status"
    set -l check_status $status
    if test -n "$gf_json"
        rm -f -- "$gf_json"
    end
    return $check_status
end
