#!/bin/sh
set -eu
cd "$(dirname "$0")"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
pkg=gl63-fans
app="$stage/usr/lib/$pkg"
mkdir -p "$stage/DEBIAN" "$stage/usr/bin" "$app"
cat > "$stage/DEBIAN/control" <<'META'
Package: gl63-fans
Version: 0.2.0
Architecture: all
Maintainer: DragonBreath local build <local@localhost>
Section: utils
Priority: optional
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo, python3-cairo, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.2), pkexec, kmod
Description: DragonBreath fan control for MSI GL63 8RC with 16P6EMS1.104
 Local GNOME fan monitor and experimental session-only curve controller.
 Contains an offline hardware simulator. No startup service.
META
install -m 755 dragonbreath.py controller.py "$app/"
install -m 644 demo.py plots.py preferences.py tray.py "$app/"
install -Dm 644 README.md "$stage/usr/share/doc/$pkg/README.md"
install -Dm 644 dragonbreath.svg "$stage/usr/share/icons/hicolor/scalable/apps/io.github.gl63.DragonBreath.svg"
install -Dm 644 io.github.gl63.DragonBreath.desktop "$stage/usr/share/applications/io.github.gl63.DragonBreath.desktop"
cat > "$stage/usr/bin/gl63-fans" <<'LAUNCH'
#!/bin/sh
exec /usr/bin/python3 -I /usr/lib/gl63-fans/dragonbreath.py "$@"
LAUNCH
cat > "$stage/usr/bin/gl63-fans-restore" <<'RESTORE'
#!/bin/sh
exec /usr/bin/python3 -I /usr/lib/gl63-fans/controller.py restore
RESTORE
ln -s gl63-fans "$stage/usr/bin/dragonbreath"
chmod 755 "$stage/usr/bin/"*
chmod 755 "$stage"
dpkg-deb --root-owner-group -Zxz --build "$stage" gl63-fans_0.2.0_all.deb
