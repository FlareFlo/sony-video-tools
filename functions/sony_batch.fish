function sony_batch --description "Batch-run a single-file transcode preset sequentially with resume and atomic temp outputs"
    argparse 'skip-transcoded' 'allow-transcoded' 'drop-rtmd' 'keep-rtmd' -- $argv
    or return 1

    if test (count $argv) -lt 3
        echo "Usage: sony_batch [--skip-transcoded] [--allow-transcoded] [--drop-rtmd|--keep-rtmd] <preset> <out_dir> <files...>" >&2
        return 1
    end

    set -l preset "$argv[1]"
    set -l out_dir "$argv[2]"
    set -l files $argv[3..]

    if not functions -q "$preset"
        echo "Error: preset function not found: $preset" >&2
        return 1
    end

    sony_preflight --quiet; or return $status
    set -lx _SONY_PREFLIGHT_DONE 1

    mkdir -p -- "$out_dir"; or return 1

    set -l preset_flags
    set -q _flag_allow_transcoded; and set -a preset_flags --allow-transcoded
    set -q _flag_drop_rtmd; and set -a preset_flags --drop-rtmd
    set -q _flag_keep_rtmd; and set -a preset_flags --keep-rtmd

    set -l ok_count 0
    set -l skipped_count 0
    set -l failed_files

    for f in $files
        if not test -f "$f"
            echo "Skipping missing file: $f" >&2
            set skipped_count (math $skipped_count + 1)
            continue
        end

        set -l base (path basename -- "$f")
        set -l out "$out_dir/"(path change-extension .mp4 -- "$base")
        if test (path resolve -- "$f") = (path resolve -- "$out")
            set out "$out_dir/"(path change-extension ".$preset.mp4" -- "$base")
        end

        if test -f "$out"
            echo "Skipping existing: $out"
            set skipped_count (math $skipped_count + 1)
            continue
        end

        # Keep `.mp4` suffix on temp output so ffmpeg/MP4Box infer the container format.
        set -l tmp "$out_dir/.tmp."(path basename -- "$out")
        rm -f -- "$tmp"

        $preset $preset_flags "$f" "$tmp"
        set -l rc $status
        if test $rc -eq 0
            mv -- "$tmp" "$out"
            set ok_count (math $ok_count + 1)
        else if test $rc -eq 2; and set -q _flag_skip_transcoded
            rm -f -- "$tmp"
            echo "Skipping already-transcoded: $f"
            set skipped_count (math $skipped_count + 1)
        else
            rm -f -- "$tmp"
            set -a failed_files "$f"
            echo "Warning: $preset failed on $f" >&2
        end
    end

    echo ""
    echo "=== sony_batch ($preset) summary ==="
    echo "Succeeded: $ok_count"
    echo "Skipped:   $skipped_count"
    echo "Failed:    "(count $failed_files)
    for f in $failed_files
        echo "  - $f" >&2
    end

    test (count $failed_files) -eq 0
end
