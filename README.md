# EVPN/VXLAN Fabric Lab with Automated Tests

[![fabric-tests](https://github.com/princewillsmith/evpn-vxlan-fabric-lab/actions/workflows/fabric-tests.yml/badge.svg)](https://github.com/princewillsmith/evpn-vxlan-fabric-lab/actions/workflows/fabric-tests.yml)

A leaf-spine data center fabric in Docker, plus a Python test suite that checks it the way a switch QA team would: functional, negative and failover tests. It also covers PIM-SM multicast and QoS (DSCP marking and a priority queue under congestion).

## Topology

```
          spine1 (RR)        spine2 (RR)
          10.0.0.1           10.0.0.2
             |   \          /   |
             |    \        /    |
             |     \      /     |
           leaf1 (VTEP)    leaf2 (VTEP)
           10.0.0.11       10.0.0.12
            |     |          |     |
        host1   mcsrc      host2   mcrcv
                172.32.1.10         172.32.2.10
       10.10.10.101/24   10.10.10.102/24
        <------- VNI 10010 (one L2 segment) ------->
```

`host1` and `host2` share one Layer 2 segment over VXLAN. `mcsrc` and `mcrcv` sit on routed segments (172.32.1.0/24 and 172.32.2.0/24) for the multicast tests.

| Layer | Design |
|---|---|
| Underlay | OSPF area 0, point-to-point links, 1 s hello / 3 s dead, ECMP across both spines |
| Overlay | iBGP AS 65000, `l2vpn evpn` address family, spines are route reflectors |
| Data plane | Linux VXLAN (UDP 4789), VNI 10010 bridged to the host ports, head-end replication for BUM traffic |
| MTU | Hosts at 1450 so a 1500-byte underlay carries the 50-byte VXLAN header |
| Multicast | PIM-SM on every fabric link, static RP 10.0.0.1 (spine1 loopback) for 239.0.0.0/8, IGMPv3 towards receivers |
| QoS | VXLAN `tos inherit` copies the inner DSCP to the outer header. Leaf access ports are capped at 20 Mbit/s with an HTB queue: EF (DSCP 46) gets 6 Mbit/s guaranteed and is served first |
| Routing stack | FRRouting 10.1.1 |

## Run it

Needs Docker (Docker Desktop works) and Python 3. No Python packages to install.

```sh
./scripts/up.sh                              # start, fix hairpin, wait for convergence
python3 -m unittest -v tests.test_fabric tests.test_multicast_qos   # run all 17 tests (pytest also works)
docker exec evpn-leaf2-1 sh /qos.sh show     # see the QoS classes and their counters
./scripts/down.sh                            # remove everything
```

## What the tests check

| Group | Test | Proves |
|---|---|---|
| Underlay | `test_ospf_adjacencies_full` | Every switch has 2 Full OSPF neighbours |
| | `test_loopbacks_reachable` | Every VTEP reaches every loopback |
| | `test_ecmp_to_remote_vtep` | Two equal-cost paths to the remote VTEP |
| Overlay | `test_evpn_sessions_established` | All EVPN BGP sessions are Established |
| | `test_vni_has_remote_vtep` | Type-3 (IMET) routes built the flood list for VNI 10010 |
| | `test_type2_mac_routes_learned` | Type-2 MAC routes: local and remote MACs in the EVPN table |
| | `test_host_to_host_across_vxlan` | Hosts on different leaves talk over the tunnel |
| MTU | `test_full_size_frame_fits` | A full 1450-byte packet with DF set gets through |
| | `test_oversize_frame_blocked` | Negative test: an oversized DF packet is refused, not silently fragmented |
| Failover | `test_spine_failure_keeps_traffic` | Stop spine1: traffic keeps flowing via spine2, leaf1 drops to one EVPN session, spine1 rejoins cleanly |

| Multicast | `test_pim_neighbors_on_leaves` | Each leaf has 2 PIM neighbours (one per spine) |
| | `test_rp_is_spine1` | Every leaf knows RP 10.0.0.1 for 239.0.0.0/8 |
| | `test_igmp_join_and_delivery` | The receiver joins with IGMP, the stream arrives with under 2% loss, leaf2 holds the (S,G) entry |
| | `test_no_join_no_delivery` | Negative test: a group nobody joined never reaches the receiver |
| QoS | `test_dscp_copied_to_outer_header` | tcpdump on leaf2 sees DSCP 46 on the outer VXLAN packet, so the underlay can queue on it |
| | `test_ef_protected_under_congestion` | 40 Mbit/s best effort + 4 Mbit/s EF into a 20 Mbit/s port: EF loses under 2% |
| | `test_without_qos_ef_suffers` | Control test: same load with one FIFO queue, EF loses over 10%. This proves the queue is what protects EF |

Last local run: 17 tests, all passing, four runs in a row.

### QoS result

Same congestion (44 Mbit/s offered into a 20 Mbit/s port), measured with iperf2:

| | EF lost | Best effort lost |
|---|---|---|
| One FIFO queue | 1,214 of 2,188 (55%) | 12,603 of 21,848 |
| HTB with EF priority | 0 of 2,188 | 13,978 of 21,849 |

## Continuous integration

GitHub Actions (`.github/workflows/fabric-tests.yml`) builds the whole fabric on every push and pull request, runs the suite with pytest, publishes a JUnit report as an artifact, and dumps OSPF/EVPN state if anything fails.

## Bug found while building it: broadcast storm

The first runs failed. Host pings dropped, and the tunnel counters showed about 500,000 packets in 3 seconds after a single ARP.

Root cause, traced with tcpdump inside the leaf namespaces:

1. Docker Desktop turns on **hairpin mode** on every bridge port.
2. leaf2 flooded host1's ARP request out to its access port. The Docker bridge reflected it straight back in.
3. leaf2's bridge now saw that ARP arriving on the access port, not the tunnel, so split horizon did not apply and it flooded it back into VXLAN.
4. leaf1 did the same. The frame looped between the two VTEPs and multiplied.

Proof: `tcpdump -Q in -i eth0` on leaf2 showed host1's own ARP request coming *in* on the access port, and the VTEP re-encapsulating it with a fresh TTL of 64.

Fix: `scripts/fix-hairpin.sh` turns hairpin off on the lab's bridge ports. It runs at startup and again after the failover test restarts a spine. The same thing happens on real fabrics when an access port is looped: this is why EVPN fabrics need storm control and loop protection at the edge.

## Finding 2: multicast black hole after the RP restarts

After adding multicast, the suite passed on a fresh fabric but failed on later runs. The receiver joined the group and got nothing.

The cause was the order of the tests. The failover test stops and restarts spine1, which is also the RP. The state right after the restart:

1. Before the restart, leaf1 (the first-hop router next to the source) had received a Register-Stop from the RP. That put its (S,G) entry into register suppression (`RegP` in `show ip pim upstream`).
2. spine1 came back with an empty multicast table, so it did not know the source existed.
3. leaf1 was still suppressed, so it sent no Register messages. leaf2 had joined the shared tree towards the RP, but no data ever reached the RP, so leaf2 never switched to the source tree.
4. Traffic resumed only when leaf1's suppression timer ran out, up to 60 seconds later.

This is standard PIM-SM behaviour, and it is why production networks use Anycast-RP (two RPs sharing one address, synced with MSDP or PIM), so losing one RP does not black-hole active sources. The test now waits for PIM to re-form and allows the source up to about 80 seconds to re-register, then measures loss on a clean burst. Anycast-RP is the next step for this lab.

## Limits

This lab does not cover RoCE, PFC or ECN. Those need switch hardware with lossless queues, and a Linux bridge cannot show them honestly.

## Lab report

Full write-up with build steps, test results, the troubleshooting log and the CI pipeline: [docs/LAB_REPORT.pdf](docs/LAB_REPORT.pdf)

## Files

```
docker-compose.yml     topology
scripts/frr-start.sh   builds each node's FRR config from its role and finds interfaces by IP
scripts/host-start.sh  puts hosts on the shared segment at MTU 1450
scripts/fix-hairpin.sh the storm fix
scripts/qos.sh         egress QoS on a leaf access port: on (EF priority), off (one FIFO), show
tests/fabric.py        helpers: docker exec, vtysh JSON, ping, wait-for-convergence
tests/test_fabric.py   underlay, overlay, MTU and failover tests
tests/test_multicast_qos.py   PIM-SM, IGMP, DSCP and priority-queue tests
.github/workflows/fabric-tests.yml   CI: build the fabric and run the suite on every push
docs/LAB_REPORT.pdf    full lab report with the troubleshooting log and CI
```
