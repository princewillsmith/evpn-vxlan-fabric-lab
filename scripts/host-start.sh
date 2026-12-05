#!/bin/sh
# Moves the host onto the shared 10.10.10.0/24 segment that VNI 10010 carries.
# MTU 1450 leaves room for the 50-byte VXLAN header on a 1500-byte underlay.
IF=$(ls /sys/class/net | grep '^eth' | head -1)
ip addr flush dev "$IF"
ip addr add "$HOST_IP" dev "$IF"
ip link set "$IF" mtu 1450 up
exec tail -f /dev/null
