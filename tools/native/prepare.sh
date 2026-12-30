#!/bin/bash
# Build the temporary Mint 27 guest from system packages, as a regular user.
set -euo pipefail
export LC_ALL=C
umask 022
src=$(dirname "$(realpath "$0")")
package=$1
[[ $EUID -ne 0 && $PWD != / && -d $package && ! -e usr && ! -e rd && ! -e usr.sfs ]]
mkdir -p usr/{bin,sbin,lib,lib64,libexec,share}
for file in mount umount systemd-tmpfiles systemd-sysusers touch tail tr sort busybox dash sh bash \
    dbus-daemon dbus-run-session dbus-send gsettings gdbus busctl systemd-run systemctl journalctl \
    loginctl udevadm kmod lsmod cinnamon xed cjs python3 python3.14 env true false cat id head grep \
    gzip sed gawk awk cut date ps sleep mkdir uname dbus-update-activation-environment xkbcomp timeout \
    wc kill tty pgrep ls readlink rm bwrap; do
    if test -f "/usr/bin/$file"; then cp -L "/usr/bin/$file" usr/bin/; fi
done
cp -L /usr/sbin/{modprobe,insmod,ldconfig} usr/sbin/
cp -L /lib64/ld-linux-x86-64.so.2 usr/lib64/
for part in lib/{x86_64-linux-gnu,systemd,udev,dbus-1.0,locale,girepository-1.0,os-release} \
    lib/{python3.14,python3/dist-packages/gi} libexec/{cinnamon,glycin-loaders} \
    share/{xkeyboard-config-2,libwacom,dbus-1,systemd,libinput,libdrm,polkit-1,defaults,glib-2.0} \
    share/{fonts/truetype/dejavu,fonts/truetype/ubuntu,fontconfig,icons/Adwaita,icons/Mint-Y,icons/hicolor} \
    share/{icons/DMZ-White,themes/Mint-Y,themes/Adwaita,cinnamon,cinnamon-session,gtk-3.0,gtksourceview-4} \
    share/{gtksourceview-3.0,X11/xkb,X11/locale,mime,xed,xapp,glycin-loaders,hunspell,glvnd,drirc.d} \
    share/{wayland-sessions,locale/en,locale/ru/LC_MESSAGES/gtk30.mo,xml/fontconfig,fonts/truetype/noto/NotoSans-Regular.ttf}; do
    if test -e "/usr/$part"; then
        rsync -rltH --relative --exclude='*.a' --exclude='*.o' --exclude='__pycache__' "/usr/./$part" usr/
    fi
done
if [[ ${2:-} == --browser ]]; then
    test -x /usr/lib/firefox/firefox
    rsync -rltH /usr/lib/firefox/ usr/lib/firefox/
fi
if [[ ${2:-} == --app ]]; then
    cp -L /usr/bin/{dirname,basename,which,find,expr,sha256sum,velocitty,firefox} usr/bin/
    for part in bin/libreoffice \
        lib/{libreoffice,firefox} lib/python3/dist-packages/{velocitty,xapp,setproctitle,uno.py,unohelper.py} \
        share/{velocitty,code,libreoffice,fonts/truetype/liberation,fonts/truetype/liberation2,terminfo} \
        lib/terminfo; do
        if test -e "/usr/$part"; then
            rsync -rltH --relative --exclude='node-compile-cache' --exclude='__pycache__' "/usr/./$part" usr/
        fi
    done
fi
if [[ ${2:-} == --system-input ]]; then
    cp -L /usr/bin/{ibus,ibus-daemon,dirname,basename,which,find,expr} usr/bin/
    cp -L /usr/libexec/ibus-* usr/libexec/
    rsync -rltH /usr/share/ibus/ usr/share/ibus/
    for client in "${@:3}"; do
        case "$client" in
            xed) ;;
            chatgpt)
                cp -P /usr/bin/chatgpt usr/bin/
                cp -L /usr/bin/wl-paste usr/bin/
                rsync -rltH /usr/lib/chatgpt/ usr/lib/chatgpt/ ;;
            firefox|chromium)
                cp -L "/usr/bin/$client" usr/bin/
                rsync -rltH "/usr/lib/$client/" "usr/lib/$client/" ;;
            code) rsync -rltH --exclude=node-compile-cache /usr/share/code/ usr/share/code/ ;;
            qt5) rsync -rltH --relative /usr/./lib/python3/dist-packages/PyQt5 usr/ ;;
            qt6) rsync -rltH --relative /usr/./lib/python3/dist-packages/{PySide6,shiboken6} usr/ ;;
            *) exit 2 ;;
        esac
    done
fi
mksquashfs usr usr.sfs -all-root -comp lz4 -noappend -no-progress -processors 2 -no-xattrs -quiet

mkdir -p rd/{dev,proc,sys,tmp,root,mod,bin,files/test/package}
cp -L /bin/busybox rd/bin/
ln -s busybox rd/bin/sh
for module in virtio_dma_buf virtio-gpu virtio_input; do
    zstd -qd -c "$(modinfo -n "$module")" > "rd/mod/$module.ko"
done
if [[ ${2:-} == --app ]]; then
    cp "$src/.."/check-{apps,editor,code,firefox,velocitty,writer}.py rd/files/test/
    mkdir -p rd/files/etc/libreoffice/registry
    cp /etc/libreoffice/{psprint.conf,soffice.sh,sofficerc} rd/files/etc/libreoffice/
    cp /etc/libreoffice/registry/main.xcd rd/files/etc/libreoffice/registry/
fi
if [[ ${2:-} == --system-input ]]; then
    cp "$src/.."/check-{apps,editor,system-input,ibus-qt,ibus-codex}.py "$src/system-input.py" rd/files/test/
fi
for directory in integrations icons; do
    if [[ -d "$package/$directory" ]]; then
        cp -R "$package/$directory" rd/files/test/package/
    fi
done
install -m 755 "$src/init" rd/init
cp "$src"/{start,guest.py} rd/files/test/
install -m 755 "$package"/{liblayout_switcher.so,layout-switcher} rd/files/test/package/
install -m 644 "$package"/{layout-switcher.desktop,install.py,build.json,install.md} rd/files/test/package/
# A checkout or archive extracted under umask 077 has owner-only modes.
# The initramfs is owned by root, but /test runs as the guest account qa.
# Normalize just the guest copies. Leave the host checkout and package alone.
find rd/files/test -type d -exec chmod 755 {} +
find rd/files/test -type f -exec chmod a+r {} +
(
    cd rd/files
    mkdir -p etc/{fonts/conf.d,pam.d,ld.so.conf.d,systemd/system,dbus-1/system.d}
    cp /etc/fonts/fonts.conf etc/fonts/
    find /etc/fonts/conf.d -type l -lname '/usr/share/fontconfig/*' -exec cp -P {} etc/fonts/conf.d/ \;
    echo /usr/lib/x86_64-linux-gnu >etc/ld.so.conf
    echo layout-test >etc/hostname
    echo '127.0.0.1 localhost layout-test' >etc/hosts
    # A single local session on tty1. No login password or network.
    printf '%s\n' 'auth required pam_deny.so' 'account required pam_permit.so' \
        'session required pam_loginuid.so' 'session required pam_systemd.so' >etc/pam.d/layout
    printf '%s\n' 'root:!:::::::' 'qa:!:::::::' >etc/shadow
    chmod 600 etc/shadow
    cat >etc/passwd <<'EOF'
root:x:0:0:root:/root:/bin/sh
nobody:x:65534:65534:nobody:/:/usr/sbin/nologin
messagebus:x:101:101:D-Bus:/:/usr/sbin/nologin
systemd-logind:x:102:102:logind:/:/usr/sbin/nologin
systemd-network:x:103:103:network:/:/usr/sbin/nologin
systemd-resolve:x:104:104:resolver:/:/usr/sbin/nologin
qa:x:1000:1000:Tester:/home/qa:/bin/bash
EOF
    cat >etc/group <<'EOF'
root:x:0:
tty:x:5:
disk:x:6:
kmem:x:15:
audio:x:29:
video:x:44:qa
render:x:45:qa
input:x:46:qa
messagebus:x:101:
systemd-logind:x:102:
systemd-network:x:103:
systemd-resolve:x:104:
systemd-journal:x:105:
qa:x:1000:
nogroup:x:65534:
EOF
    cat >etc/systemd/system/qa.service <<'EOF'
[Unit]
After=systemd-udev-trigger.service systemd-user-sessions.service systemd-logind.service dbus.service
Wants=systemd-user-sessions.service systemd-logind.service dbus.service systemd-udev-trigger.service
[Service]
NoNewPrivileges=yes
CapabilityBoundingSet=
AmbientCapabilities=
User=qa
PAMName=layout
TTYPath=/dev/tty1
StandardInput=tty
StandardOutput=tty
StandardError=tty
Environment=XDG_SESSION_TYPE=wayland XDG_SESSION_CLASS=user XDG_CURRENT_DESKTOP=X-Cinnamon XDG_SESSION_DESKTOP=cinnamon XDG_SEAT=seat0 XDG_VTNR=1 LANG=C.UTF-8
ExecStart=/usr/bin/dbus-run-session --config-file=/test/session.conf -- /bin/bash /test/start
EOF
    cat >etc/systemd/system/qa-monitor.service <<'EOF'
[Unit]
Wants=qa.service
[Service]
ExecStart=/bin/bash /test/monitor
EOF
    cat >test/monitor <<'EOF'
for i in {1..100}; do
    if test -e /tmp/done; then break; fi
    sleep 1
done
/usr/bin/busybox poweroff -f
EOF
    cat >test/session.conf <<'EOF'
<busconfig>
  <type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth>
  <policy context="default">
    <allow user="qa"/><allow own="*"/><allow send_destination="*"/><allow receive_sender="*"/>
  </policy>
</busconfig>
EOF
)
cd rd
find . -print0 | cpio --quiet -0 -o -H newc --owner=0:0 > ../initrd
