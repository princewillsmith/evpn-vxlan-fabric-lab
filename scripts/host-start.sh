#!/bin/sh
# VXLAN hosts (HOST_IP set): move onto the shared 10.10.10.0/24 segment that
# VNI 10010 carries. MTU 1450 leaves room for the 50-byte VXLAN header.
# Multicast hosts (GW set): keep the Docker address, route via the leaf.
IF=$(ls /sys/class/net | grep '^eth' | head -1)
if [ -n "$HOST_IP" ]; then
  ip addr flush dev "$IF"
  ip addr add "$HOST_IP" dev "$IF"
  ip link set "$IF" mtu 1450 up
fi
if [ -n "$GW" ]; then
  ip route replace default via "$GW"
fi
exec tail -f /dev/null
