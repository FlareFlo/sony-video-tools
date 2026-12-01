#!/usr/bin/env fish

set -l repo_dir (path resolve -- (status dirname))
set -l functions_dir "$repo_dir/functions"

set -l fish_config_dir "$HOME/.config/fish"
if set -q XDG_CONFIG_HOME; and test -n "$XDG_CONFIG_HOME"
    set fish_config_dir "$XDG_CONFIG_HOME/fish"
end
set -l conf_file "$fish_config_dir/conf.d/sony-video-tools.fish"

if contains -- --uninstall $argv; or contains -- -u $argv
    if test -f "$conf_file"
        rm -- "$conf_file"
        echo "Removed $conf_file"
    else
        echo "Nothing to remove ($conf_file does not exist)"
    end
    exit 0
end

if not test -d "$functions_dir"
    echo "Error: functions directory not found at $functions_dir" >&2
    exit 1
end

mkdir -p -- (path dirname -- "$conf_file")

set -l escaped_dir (string escape -- "$functions_dir")
printf '%s\n' \
    "# Load sony-video-tools functions" \
    "set -l functions_dir $escaped_dir" \
    'if test -d "$functions_dir"; and not contains -- "$functions_dir" $fish_function_path' \
    '    set -ga fish_function_path "$functions_dir"' \
    'end' \
    > "$conf_file"

echo "Installed $conf_file"
echo "Run 'source $conf_file' or start a new fish shell to load functions."
