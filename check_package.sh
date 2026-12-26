#!/bin/sh
set -eu
cd "$(dirname "$0")"
version=$(/usr/bin/python3 -c 'from version import VERSION; print(VERSION)')
if [ "$#" -gt 0 ] && [ "$1" != "v$version" ]; then
    echo "Expected release tag v$version" >&2
    exit 1
fi
desktop-file-validate io.github.gl63.DragonBreath.desktop
./build.sh
pkg="gl63-fans_${version}_all.deb"
test "$(dpkg-deb -f "$pkg" Version)" = "$version"
test "$(dpkg-deb -f "$pkg" Architecture)" = all
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
dpkg-deb -x "$pkg" "$stage"
app="$stage/usr/lib/gl63-fans"
for file in dashboard.py controller.py demo.py dragonbreath.py session_power.py sleep_guard.py version.py gl63_control/*.py; do
    cmp "$file" "$app/$file"
done
for image in dashboard fan-control history settings compact; do
    file="docs/$image-v0419.webp"
    grep -Fq "($file)" README.md
    cmp "$file" "$stage/usr/share/doc/gl63-fans/$file"
done
cmp COPYRIGHT "$stage/usr/share/doc/gl63-fans/copyright"
cmp LICENSE "$stage/usr/share/doc/gl63-fans/LICENSE"
# Invalid arguments are rejected before device discovery, even when run as root.
if /usr/bin/python3 -I "$app/controller.py" invalid 2>"$stage/error"; then
    exit 1
fi
grep -q 'Choose monitor, control or restore' "$stage/error"
printf '%s\n' '{"op":"read"}' | /usr/bin/python3 -I "$app/demo.py" > "$stage/reply"
/usr/bin/python3 -I -c 'import json, sys
reply = json.load(sys.stdin)
if reply["active"] or not reply["original"]:
    sys.exit("Unexpected simulator state")' < "$stage/reply"
sha256sum "$pkg" > "$pkg.sha256"
sha256sum -c "$pkg.sha256"
