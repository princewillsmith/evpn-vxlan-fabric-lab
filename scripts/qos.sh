#!/bin/sh
# Egress QoS on a leaf's access port (the port towards its VXLAN host).
# The port is capped at 20 Mbit/s so we can congest it on purpose.
#   qos.sh on   HTB with a priority class for EF (DSCP 46) traffic
#   qos.sh off  same 20 Mbit/s cap, one FIFO queue, no priority
#   qos.sh show print the qdisc, classes and counters
set -e
IF=$(ls /sys/class/net/br10/brif | grep -v vxlan)
RATE=20mbit
tc qdisc del dev "$IF" root 2>/dev/null || true
case "$1" in
  on)
    tc qdisc add dev "$IF" root handle 1: htb default 20 r2q 100
    tc class add dev "$IF" parent 1: classid 1:1 htb rate $RATE ceil $RATE
    # EF: guaranteed 6 Mbit/s, served first (prio 0), may borrow up to the cap
    tc class add dev "$IF" parent 1:1 classid 1:10 htb rate 6mbit ceil $RATE prio 0
    # Best effort: the rest, served after EF
    tc class add dev "$IF" parent 1:1 classid 1:20 htb rate 14mbit ceil $RATE prio 1
    tc qdisc add dev "$IF" parent 1:10 handle 10: pfifo limit 300
    tc qdisc add dev "$IF" parent 1:20 handle 20: pfifo limit 100
    # DSCP 46 = TOS byte 0xb8; mask 0xfc ignores the two ECN bits
    tc filter add dev "$IF" parent 1: protocol ip prio 1 u32 match ip tos 0xb8 0xfc flowid 1:10
    ;;
  off)
    tc qdisc add dev "$IF" root handle 1: htb default 20 r2q 100
    tc class add dev "$IF" parent 1: classid 1:20 htb rate $RATE ceil $RATE
    tc qdisc add dev "$IF" parent 1:20 handle 20: pfifo limit 150
    ;;
  show) ;;
  *) echo "usage: $0 on|off|show"; exit 1 ;;
esac
tc -s class show dev "$IF"
