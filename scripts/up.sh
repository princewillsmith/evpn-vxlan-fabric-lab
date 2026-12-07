#!/bin/sh
# Start the fabric, disable Docker hairpin, wait for EVPN to converge.
set -e
cd "$(dirname "$0")/.."
docker compose -p evpn up -d --build
sh scripts/fix-hairpin.sh
echo "Waiting for EVPN sessions..."
for i in $(seq 1 60); do
  up=$(docker exec evpn-leaf1-1 vtysh -c 'show bgp l2vpn evpn summary' 2>/dev/null | awk '/^spine/ && $10 ~ /^[0-9]+$/' | wc -l || true)
  if [ "$up" -ge 2 ] && docker exec evpn-host1-1 ping -c1 -W1 10.10.10.102 >/dev/null 2>&1; then
    for leaf in leaf1 leaf2; do docker exec evpn-$leaf-1 sh /qos.sh on >/dev/null; done
    echo "Fabric ready: EVPN up, host1 reaches host2, QoS on"; exit 0
  fi
  sleep 1
done
echo "Fabric did not converge in 60s"; exit 1
