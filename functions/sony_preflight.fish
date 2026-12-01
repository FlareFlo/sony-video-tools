function sony_preflight --description "Verify required and optional tools for sony-video-tools"
    set -l quiet 0
    if contains -- --quiet $argv; or contains -- -q $argv
        set quiet 1
    end

    set -l missing_required 0
    if test $quiet -eq 0
        echo "=== sony-video-tools preflight ==="
    end

    if command -q ffmpeg
        set -l ffmpeg_ver (ffmpeg -version 2>/dev/null | head -n 1)
        if ffmpeg -hide_banner -encoders 2>/dev/null | string match -q '*libsvtav1*'
            test $quiet -eq 0; and echo "[OK]       ffmpeg (libsvtav1): $ffmpeg_ver"
        else
            echo "[MISSING]  ffmpeg lacks libsvtav1 encoder: $ffmpeg_ver" >&2
            set missing_required (math $missing_required + 1)
        end
    else
        echo "[MISSING]  ffmpeg not found in PATH" >&2
        set missing_required (math $missing_required + 1)
    end

    if command -q ffprobe
        test $quiet -eq 0; and echo "[OK]       ffprobe: "(command -s ffprobe)
    else
        echo "[MISSING]  ffprobe not found in PATH" >&2
        set missing_required (math $missing_required + 1)
    end

    if command -q MP4Box
        test $quiet -eq 0; and echo "[OK]       MP4Box: "(command -s MP4Box)
    else
        echo "[MISSING]  MP4Box (gpac) not found in PATH" >&2
        set missing_required (math $missing_required + 1)
    end

    if command -q python3
        test $quiet -eq 0; and echo "[OK]       python3: "(python3 --version 2>&1)
    else
        echo "[MISSING]  python3 not found in PATH" >&2
        set missing_required (math $missing_required + 1)
    end

    set -g _sony_gyroflow_bin ""
    if set -q GYROFLOW_BIN; and test -x "$GYROFLOW_BIN"
        set -g _sony_gyroflow_bin "$GYROFLOW_BIN"
    else if command -q gyroflow
        set -g _sony_gyroflow_bin (command -s gyroflow)
    else if test -x "$HOME/Desktop/Gyroflow/gyroflow"
        set -g _sony_gyroflow_bin "$HOME/Desktop/Gyroflow/gyroflow"
    end

    if test $quiet -eq 0
        if test -n "$_sony_gyroflow_bin"
            echo "[OK]       gyroflow (optional): $_sony_gyroflow_bin"
        else
            echo "[OPTIONAL] gyroflow not found (Gyroflow CLI check will be skipped)"
        end
    end

    test $missing_required -eq 0
end
