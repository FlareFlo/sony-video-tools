function _sony_transcode --description "Shared Sony BT.709/S-Cinetone AV1 transcode pipeline preserving rtmd and nrtm metadata"
    argparse 'l/label=' 'c/crf=' 'p/preset=' 'allow-transcoded' 'drop-rtmd' 'keep-rtmd' -- $argv
    or return 1

    set -l label "4k60"
    set -q _flag_label; and set label "$_flag_label"

    set -l crf "24"
    set -q _flag_crf; and set crf "$_flag_crf"

    set -l svt_preset "4"
    set -q _flag_preset; and set svt_preset "$_flag_preset"

    if set -q argv[1]
        set -f file "$argv[1]"
        if set -q argv[2]
            set -f output_video "$argv[2]"
        else
            set -f output_video (path change-extension .av1.mp4 -- "$file")
        end
    else if not set -q file; or test -z "$file"
        echo "Usage: $label [--allow-transcoded] [--drop-rtmd|--keep-rtmd] <input> [output]" >&2
        return 1
    else if not set -q output_video; or test -z "$output_video"
        set -f output_video (path change-extension .av1.mp4 -- "$file")
    end

    if not set -q _SONY_PREFLIGHT_DONE
        sony_preflight --quiet; or return $status
    end

    if not test -f "$file"
        echo "Error: input file not found: $file" >&2
        return 1
    end

    set -l repo_dir (path dirname -- (path dirname -- (functions --details _sony_transcode)))
    set -l sony_mp4 "$repo_dir/scripts/sony_mp4.py"
    if not test -f "$sony_mp4"
        echo "Error: helper script not found: $sony_mp4" >&2
        return 1
    end

    set -l preflight_flags
    set -q _flag_allow_transcoded; and set -a preflight_flags --allow-transcoded
    set -q _flag_drop_rtmd; and set -a preflight_flags --drop-rtmd
    set -q _flag_keep_rtmd; and set -a preflight_flags --keep-rtmd

    set -l preflight_out (python3 "$sony_mp4" preflight $preflight_flags "$file")
    or return $status

    set -l rtmd_track_id ""
    if test "$preflight_out[1]" != none
        set rtmd_track_id "$preflight_out[1]"
    end
    set -l expects_imu "$preflight_out[2]"
    set -l rtmd_action "$preflight_out[3]"

    # `-map 0:a?` copies PCM audio when present while safely skipping missing audio (e.g. S&Q clips).
    ffmpeg -i "$file" \
      -map 0:v -map 0:a? \
      -c:v libsvtav1 -preset "$svt_preset" -crf "$crf" -pix_fmt yuv420p10le \
      -c:a copy \
      -map_metadata 0 -movflags use_metadata_tags+write_colr \
      -color_primaries bt709 -color_trc bt709 -colorspace bt709 \
      "$output_video"
    or return $status

    if test "$rtmd_action" = keep
        # Copy Sony rtmd timed gyro/telemetry stream skipped by ffmpeg;
        # -keep-utc avoids overwriting track/media timestamps.
        # Docs: https://wiki.gpac.io/MP4Box/mp4box-import-options/
        MP4Box -keep-utc -add "$file#$rtmd_track_id" "$output_video"
        or return $status
    else if test "$rtmd_action" = none
        echo "Warning: no rtmd metadata stream found in $file" >&2
    end

    python3 "$sony_mp4" copy-nrtm "$file" "$output_video"
    or return $status

    # Optional quick Gyroflow check (~0.2s) only when source actually carries IMU data.
    set -l gf_json ""
    set -l gf_status "skipped"
    if test "$expects_imu" != 1
        set gf_status "no-imu"
    else if test -n "$_sony_gyroflow_bin"
        set gf_json (mktemp --suffix=.json)
        if "$_sony_gyroflow_bin" --export-metadata "3:$gf_json" "$output_video" >/dev/null 2>&1
            set gf_status "ok"
        else
            set gf_status "error"
        end
    end

    set -l verify_flags
    test "$rtmd_action" = drop; and set -a verify_flags --rtmd-dropped

    python3 "$sony_mp4" verify "$file" "$output_video" \
      --expected-codec av1 --label "$label" --gf-json "$gf_json" --gf-status "$gf_status" $verify_flags
    set -l check_status $status
    if test -n "$gf_json"
        rm -f -- "$gf_json"
    end
    return $check_status
end
