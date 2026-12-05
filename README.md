# EVPN/VXLAN Fabric Lab with Automated Tests

[![fabric-tests](https://github.com/princewillsmith/evpn-vxlan-fabric-lab/actions/workflows/fabric-tests.yml/badge.svg)](https://github.com/princewillsmith/evpn-vxlan-fabric-lab/actions/workflows/fabric-tests.yml)

A leaf-spine data center fabric in Docker, plus a Python test suite that checks it the way a switch QA team would: functional, negative and failover tests.

## Topology

```
          spine1 (RR)        spine2 (RR)
          10.0.0.1           10.0.0.2
             |   \          /   |
             |    \        /    |
             |     \      /     |
           leaf1 (VTEP)    leaf2 (VTEP)
           10.0.0.11       10.0.0.12
              |                 |
            host1             host2
       10.10.10.101/24   10.10.10.102/24
        <------- VNI 10010 (one L2 segment) ------->
```

| Layer | Design |
|---|---|
| Underlay | OSPF area 0, point-to-point links, 1 s hello / 3 s dead, ECMP across both spines |
| Overlay | iBGP AS 65000, `l2vpn evpn` address family, spines are route reflectors |
| Data plane | Linux VXLAN (UDP 4789), VNI 10010 bridged to the host ports, head-end replication for BUM traffic |
| MTU | Hosts at 1450 so a 1500-byte underlay carries the 50-byte VXLAN header |
| Routing stack | FRRouting 10.1.1 |

## Run it

Needs Docker (Docker Desktop works) and Python 3. No Python packages to install.

```sh
./scripts/up.sh                              # start, fix hairpin, wait for convergence
python3 -m unittest -v tests.test_fabric     # run the tests (pytest also works)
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

Last local run: 10 tests, all passing, run twice in a row.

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

## Lab report

Full write-up with build steps, test results, the troubleshooting log and the CI pipeline: [docs/LAB_REPORT.pdf](docs/LAB_REPORT.pdf)

## Files

```
docker-compose.yml     topology
scripts/frr-start.sh   builds each node's FRR config from its role and finds interfaces by IP
scripts/host-start.sh  puts hosts on the shared segment at MTU 1450
scripts/fix-hairpin.sh the storm fix
tests/fabric.py        helpers: docker exec, vtysh JSON, ping, wait-for-convergence
tests/test_fabric.py   the test suite
.github/workflows/fabric-tests.yml   CI: build the fabric and run the suite on every push
docs/LAB_REPORT.pdf    full lab report with the troubleshooting log and CI
```
