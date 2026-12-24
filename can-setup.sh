#!/bin/sh
# Run once with sudo, or again to change the bitrate.
set -eu

stop() {
    echo "$1" >&2
    exit "${2:-1}"
}

[ "$(id -u)" = 0 ] || stop "Run this as root with sudo."
speed=${1-1000000}
case "$#:$speed" in
    0:1000000|1:1000000|1:500000|1:250000) ;;
    *) stop "Usage: can-setup.sh [1000000|500000|250000]" ;;
esac
command -v ip >/dev/null || stop "Missing ip. Install iproute2."

# Honor the test prefix even in root-run tests so they never write to host /etc.
root=${KLIPPANTRY_ROOT:-}
interfaces=$root/etc/network/interfaces
network=$root/etc/systemd/network
net=$root/sys/class/net
ifcfg=$interfaces.d/can0
unit=$network/25-can.network
rule=$root/etc/udev/rules.d/10-can.rules

managed() {
    [ -f "$1" ] && head -n 1 "$1" | grep -qx '# Managed by Klippantry'
}

for file in "$interfaces" "$interfaces.d/"* "$network/"*.network; do
    [ -f "$file" ] || continue
    managed "$file" && continue
    if grep -Eq -e '^[[:space:]]*iface[[:space:]]+can' \
        -e '^[[:space:]]*Name[[:space:]]*=[[:space:]]*([^#;[:space:]]+[[:space:]]+)*"?can' \
        -e '^[[:space:]]*Kind[[:space:]]*=[[:space:]]*"?can"?([[:space:]#;]|$)' "$file"; then
        stop "CAN is already configured in $file." 3
    fi
done

is_can() {
    [ -f "$1/type" ] && [ "$(cat "$1/type")" = 280 ]
}

# Check all destinations before creating even the first directory.
check_target() {
    if [ -L "$1" ] || { [ -e "$1" ] && ! managed "$1"; }; then
        stop "Refusing to overwrite $1." 3
    fi
}

tmp=
trap 'if [ -n "$tmp" ]; then rm -f "$tmp"; fi' EXIT
write_config() {
    mkdir -p "${1%/*}"
    tmp=$(mktemp "$1.XXXXXX")
    { echo "# Managed by Klippantry"; cat; } > "$tmp"
    chmod 0644 "$tmp"
    mv -f "$tmp" "$1"
    tmp=
}

if command -v ifup >/dev/null && [ -f "$interfaces" ] &&
    grep -Eq -e '^[[:space:]]*source-directory[[:space:]]+(/etc/network/)?interfaces[.]d/?([[:space:]]|$)' \
        -e '^[[:space:]]*source[[:space:]]+(/etc/network/)?interfaces[.]d/(\*|can0)([[:space:]]|$)' "$interfaces"; then
    check_target "$ifcfg"
    write_config "$ifcfg" <<EOF
allow-hotplug can0
iface can0 can static
    bitrate $speed
    up ip link set \$IFACE txqueuelen 128

allow-hotplug can1
iface can1 can static
    bitrate $speed
    up ip link set \$IFACE txqueuelen 128
EOF
    for name in can0 can1; do
        is_can "$net/$name" || continue
        ifdown --force "$name" || ip link set "$name" down
        ifup "$name"
    done
    undo=$ifcfg
else
    check_target "$unit"
    check_target "$rule"
    state=$(systemctl is-enabled systemd-networkd.service) || :
    case "$state" in
        masked*) stop "systemd-networkd is masked." 3 ;;
        enabled) ;;
        disabled|enabled-runtime)
            for file in "$network/"*.network "$root/run/systemd/network/"*.network \
                "$root/usr/local/lib/systemd/network/"*.network "$root/usr/lib/systemd/network/"*.network; do
                [ "$file" = "$unit" ] && continue
                # systemd's own files for containers and the like touch no real interface.
                case "$file" in
                    "$root/usr/lib/"*/80-container-*|"$root/usr/lib/"*/80-vm-*|"$root/usr/lib/"*/80-namespace-*) continue ;;
                    "$root/usr/lib/"*/80-6rd-tunnel*|"$root/usr/lib/"*/80-wifi-adhoc.network) continue ;;
                esac
                if [ -e "$file" ] || [ -L "$file" ]; then
                    stop "systemd-networkd is not enabled and would also load $file." 3
                fi
            done ;;
        *) stop "Cannot tell if systemd-networkd is enabled ($state)." ;;
    esac

    write_config "$unit" <<EOF
[Match]
Name=can*
Type=can

[CAN]
BitRate=$speed
RestartSec=0.1s

[Link]
RequiredForOnline=no
EOF
    write_config "$rule" <<'EOF'
SUBSYSTEM=="net", ACTION=="change|add", KERNEL=="can*", ATTR{type}=="280", ATTR{tx_queue_len}="128"
EOF
    if [ "$state" != enabled ]; then
        online=$(systemctl is-enabled systemd-networkd-wait-online.service) || :
        systemctl enable --now systemd-networkd.service
        # Enabled along with networkd, it would hold up every start for two minutes.
        [ "$online" = enabled ] || systemctl disable systemd-networkd-wait-online.service
    fi
    udevadm control --reload
    networkctl reload
    for path in "$net/"can*; do
        is_can "$path" || continue
        name=${path##*/}
        ip link set "$name" down
        networkctl reconfigure "$name"
        ip link set "$name" txqueuelen 128
    done
    undo="$unit $rule"
fi

found=no
for path in "$net/"can*; do
    is_can "$path" || continue
    found=yes
    ip -details link show dev "${path##*/}"
done
if [ "$found" = no ]; then
    echo "No CAN interface yet. It will come up automatically when you plug in the adapter."
fi
echo "To undo, delete $undo and reboot."
