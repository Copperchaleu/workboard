#!/bin/sh
set -eu
CDPATH= cd -P "$(dirname "$0")"
project=$(pwd -P)
probe='import sys; sys.exit(sys.version_info[:2] < (3, 10))'
if [ "${WORKBOARD_MANAGED_PYTHON:-}" != 1 ]; then
    for candidate in "$project/.venv/bin/python" python3 python python3.14 python3.13 python3.12 python3.11 python3.10; do
        path=$(command -v "$candidate") || continue
        # On macOS the /usr/bin stub can open the Command Line Tools install dialog.
        if [ "$path" = /usr/bin/python3 ] && [ -x /usr/bin/xcode-select ] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
            continue
        fi
        if "$path" -I -c "$probe" >/dev/null 2>&1; then
            exec "$path" "$project/start.py" "$@"
        fi
    done
fi

runtime="$project/.workboard-runtime"
export WORKBOARD_MANAGED_PYTHON=1
export UV_CACHE_DIR="$runtime/uv-cache" UV_PYTHON_CACHE_DIR="$runtime/python-cache"
export UV_PYTHON_INSTALL_DIR="$runtime/python" UV_PYTHON_BIN_DIR="$runtime/bin"
export UV_PYTHON_INSTALL_BIN=1 UV_NO_MODIFY_PATH=1 UV_NO_CONFIG=1
python="$UV_PYTHON_BIN_DIR/python3.12"
if [ ! -x "$python" ] || ! "$python" -I -c "$probe" >/dev/null 2>&1; then
    echo "正在准备工作台专用 Python，首次下载需要网络连接。" >&2
    version=0.13.10
    uv="$runtime/uv-$version"
    if [ ! -x "$uv" ]; then
        mkdir -p "$runtime"
        (
            scratch=$(mktemp -d "$runtime/.install-XXXXXX")
            trap 'rm -rf "$scratch"' EXIT
            trap 'exit 1' HUP INT TERM
            script="$scratch/uv-installer.sh"
            url="https://github.com/astral-sh/uv/releases/download/$version/uv-installer.sh"
            if command -v curl >/dev/null 2>&1; then
                curl --fail --location --show-error --silent --proto '=https' --proto-redir '=https' --retry 2 "$url" -o "$script"
            elif command -v wget >/dev/null 2>&1; then
                wget -O "$script" "$url"
            else
                echo "自动下载需要 curl 或 wget。也可安装 Python 3.10 以上版本后重新启动。" >&2; exit 1
            fi
            if command -v sha256sum >/dev/null 2>&1; then
                digest=$(sha256sum < "$script")
            elif command -v shasum >/dev/null 2>&1; then
                digest=$(shasum -a 256 < "$script")
            else
                echo "校验安装包需要 sha256sum 或 shasum。" >&2; exit 1
            fi
            # SHA-256 of the installer in Astral's pinned GitHub release.
            if [ "${digest%% *}" != 51781aafe6950cc659f79873e1bdca55fbb9da6e0ef650bf98093a0f0aaaf453 ]; then
                echo "uv 安装程序的 SHA-256 校验失败，请检查下载后重试。" >&2; exit 1
            fi
            UV_UNMANAGED_INSTALL="$scratch/bin" sh "$script"
            mv -f "$scratch/bin/uv" "$uv"
        )
    fi
    "$uv" --quiet python install 3.12
fi
exec "$python" "$project/start.py" "$@"
