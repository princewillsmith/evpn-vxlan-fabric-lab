#!/bin/sh
# Docker Desktop turns on hairpin mode on bridge ports. Hairpin reflects a
# leaf's own flooded BUM frames back into its access port, the leaf floods them
# into the VXLAN tunnel again, and the fabric melts down in a broadcast storm.
# This turns hairpin off on every port of this lab's Docker bridges.
set -e
BRS=""
for n in $(docker network ls --filter label=com.docker.compose.project=evpn -q); do
  BRS="$BRS br-$(echo "$n" | cut -c1-12)"
done
docker run --rm --privileged --net host evpn-host:latest sh -c "
  for br in $BRS; do
    for p in \$(ls /sys/class/net/\$br/brif); do bridge link set dev \$p hairpin off; done
  done
  echo hairpin still on: \$(bridge -d link show | grep -c 'hairpin on')"
