#!/bin/sh
# Install srvctl on Gentoo (or any Linux with Python >= 3.9). Run as root.
#
#   sh install.sh               install or upgrade
#   sh install.sh --uninstall   remove the program (config and history are kept)
#
# Paths can be overridden: PREFIX (/usr/local), ETC (/etc), VARLIB (/var/lib/srvctl).
set -eu

PREFIX="${PREFIX:-/usr/local}"
ETC="${ETC:-/etc}"
VARLIB="${VARLIB:-/var/lib/srvctl}"
LIBDIR="$PREFIX/lib/srvctl"
WRAPPER="$PREFIX/sbin/srvctl"
SRC="$(cd "$(dirname "$0")" && pwd)/src/srvctl"

if [ "$(id -u)" -ne 0 ] && [ -z "${SRVCTL_ALLOW_NONROOT:-}" ]; then
    echo "install.sh: run as root (sudo sh install.sh)" >&2
    exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
    rm -rf "$LIBDIR" "$WRAPPER"
    echo "Removed $WRAPPER and $LIBDIR."
    echo "Kept $ETC/srvctl.conf and $VARLIB (delete them by hand if you want)."
    exit 0
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "install.sh: python3 not found (emerge dev-lang/python)" >&2
    exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
    echo "install.sh: srvctl needs Python 3.9 or newer" >&2
    exit 1
fi
if [ ! -f "$SRC/cli.py" ]; then
    echo "install.sh: cannot find $SRC (run it from the srvctl checkout)" >&2
    exit 1
fi

mkdir -p "$LIBDIR" "$PREFIX/sbin" "$ETC" "$VARLIB"
rm -rf "$LIBDIR/srvctl"
cp -R "$SRC" "$LIBDIR/srvctl"
find "$LIBDIR" -name __pycache__ -type d -prune -exec rm -rf {} +

cat > "$WRAPPER" <<WRAP
#!/bin/sh
exec python3 -c "import sys; sys.path.insert(0, '$LIBDIR'); from srvctl.cli import main; sys.exit(main(sys.argv[1:]))" "\$@"
WRAP
chmod 755 "$WRAPPER"

if [ -e "$ETC/srvctl.conf" ]; then
    echo "Kept existing $ETC/srvctl.conf."
else
    python3 -c "import sys; sys.path.insert(0, '$LIBDIR'); from srvctl.config import write_default_config; write_default_config('$ETC/srvctl.conf')"
    echo "Wrote $ETC/srvctl.conf."
fi
chmod 750 "$VARLIB"

echo "Installed $WRAPPER."
missing=""
for pair in mdadm:sys-fs/mdadm smartctl:sys-apps/smartmontools glsa-check:app-portage/gentoolkit; do
    cmd="${pair%%:*}"
    pkg="${pair#*:}"
    command -v "$cmd" >/dev/null 2>&1 || missing="$missing $pkg"
done
if [ -n "$missing" ]; then
    echo "For full checks, install:  emerge --ask$missing"
fi
echo "Try:  srvctl status    srvctl raid disks    srvctl watch"
