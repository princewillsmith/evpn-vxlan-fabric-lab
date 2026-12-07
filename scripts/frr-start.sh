#!/bin/sh
# Builds the node's FRR config from its role, then starts FRR.
# Interface names are found by IP, because Docker does not fix their order.
set -e
VNI=10010
ip addr add "$LO/32" dev lo 2>/dev/null || true
ACCESS_IF=""
MC_IF=""
FABRIC_IFS=""
for ifc in $(ls /sys/class/net | grep '^eth'); do
  addr=$(ip -4 -o addr show dev "$ifc" | awk '{print $4}')
  case "$addr" in
    ${ACCESS_NET:-none}*) ACCESS_IF=$ifc ;;
    ${MC_NET:-none}*) MC_IF=$ifc ;;
    172.30.*) FABRIC_IFS="$FABRIC_IFS $ifc" ;;
  esac
done

if [ "$ROLE" = leaf ]; then
  # Layer 2 VNI: host port + VXLAN tunnel in one bridge
  ip addr flush dev "$ACCESS_IF"
  ip link add br10 type bridge
  ip link set br10 addrgenmode none
  # tos inherit: copy the inner DSCP into the outer header so the underlay can see it
  ip link add vxlan10 type vxlan id $VNI local "$LO" dstport 4789 nolearning tos inherit
  ip link set vxlan10 master br10 addrgenmode none
  ip link set vxlan10 type bridge_slave neigh_suppress off learning off
  ip link set "$ACCESS_IF" master br10
  ip link set vxlan10 up; ip link set br10 up; ip link set "$ACCESS_IF" up
fi

C=/etc/frr/frr.conf
{
  echo "frr defaults datacenter"
  echo "hostname $(hostname)"
  echo "service integrated-vtysh-config"
  for ifc in $FABRIC_IFS; do
    echo "interface $ifc"
    echo " ip ospf network point-to-point"
    echo " ip ospf hello-interval 1"
    echo " ip ospf dead-interval 3"
    echo " ip pim"
  done
  # Loopback in PIM so spine1 can act as the RP at 10.0.0.1
  echo "interface lo"
  echo " ip pim"
  if [ -n "$MC_IF" ]; then
    # Routed multicast segment: PIM towards the fabric, IGMP towards receivers
    echo "interface $MC_IF"
    echo " ip ospf passive"
    echo " ip pim"
    echo " ip igmp"
  fi
  echo "ip pim rp 10.0.0.1 239.0.0.0/8"
  echo "router ospf"
  echo " ospf router-id $LO"
  echo " network $LO/32 area 0"
  echo " network 172.30.0.0/16 area 0"
  echo " network 172.32.0.0/16 area 0"
  echo "router bgp 65000"
  echo " bgp router-id $LO"
  echo " no bgp default ipv4-unicast"
  echo " neighbor FABRIC peer-group"
  echo " neighbor FABRIC remote-as 65000"
  echo " neighbor FABRIC update-source lo"
  echo " neighbor FABRIC timers 1 3"
  if [ "$ROLE" = spine ]; then
    for p in 10.0.0.11 10.0.0.12; do echo " neighbor $p peer-group FABRIC"; done
    echo " address-family l2vpn evpn"
    echo "  neighbor FABRIC activate"
    echo "  neighbor FABRIC route-reflector-client"
  else
    for p in 10.0.0.1 10.0.0.2; do echo " neighbor $p peer-group FABRIC"; done
    echo " address-family l2vpn evpn"
    echo "  neighbor FABRIC activate"
    echo "  advertise-all-vni"
  fi
  echo " exit-address-family"
} > $C
chown frr:frr $C 2>/dev/null || true
touch /etc/frr/vtysh.conf  # silences a harmless vtysh warning
/usr/lib/frr/frrinit.sh start
exec tail -f /dev/null
