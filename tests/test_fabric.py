"""Functional, negative and failover tests for the EVPN/VXLAN fabric.

Run with:  python3 -m unittest -v tests.test_fabric   (pytest also works)
"""
import subprocess
import time
import unittest

from tests.fabric import compose, ping, sh, vtysh_json, wait_for

LEAVES = {"leaf1": "10.0.0.11", "leaf2": "10.0.0.12"}
SPINES = {"spine1": "10.0.0.1", "spine2": "10.0.0.2"}
VNI = 10010
H1, H2 = "10.10.10.101", "10.10.10.102"


def ospf_full(node):
    nbrs = vtysh_json(node, "show ip ospf neighbor").get("neighbors", {})
    return sum(1 for v in nbrs.values() for n in v if n.get("nbrState", "").startswith("Full"))


def evpn_peers_up(node):
    peers = vtysh_json(node, "show bgp l2vpn evpn summary").get("peers", {})
    return sum(1 for p in peers.values() if p.get("state") == "Established")


class T1Underlay(unittest.TestCase):
    def test_ospf_adjacencies_full(self):
        for node in list(LEAVES) + list(SPINES):
            self.assertTrue(wait_for(lambda: ospf_full(node) == 2), f"{node}: OSPF not Full x2")

    def test_loopbacks_reachable(self):
        for leaf in LEAVES:
            for lo in list(LEAVES.values()) + list(SPINES.values()):
                self.assertTrue(wait_for(lambda: sh(leaf, f"ping -c1 -W1 {lo}", False).returncode == 0, 20),
                                f"{leaf} cannot reach loopback {lo}")

    def test_ecmp_to_remote_vtep(self):
        r = vtysh_json("leaf1", "show ip route 10.0.0.12/32")
        hops = r["10.0.0.12/32"][0]["nexthops"]
        self.assertEqual(len(hops), 2, "expected 2 equal-cost paths (one per spine)")


class T2Overlay(unittest.TestCase):
    def test_evpn_sessions_established(self):
        for node in LEAVES:
            self.assertTrue(wait_for(lambda: evpn_peers_up(node) == 2), f"{node}: EVPN peers not up")
        for node in SPINES:
            self.assertTrue(wait_for(lambda: evpn_peers_up(node) == 2), f"{node}: EVPN peers not up")

    def test_vni_has_remote_vtep(self):
        for leaf, lo in LEAVES.items():
            other = [v for k, v in LEAVES.items() if k != leaf][0]
            def check():
                vni = vtysh_json(leaf, f"show evpn vni {VNI}")
                vteps = [v.get("ip") for v in vni.get("remoteVteps", [])]
                return other in vteps
            self.assertTrue(wait_for(check), f"{leaf}: remote VTEP {other} missing on VNI {VNI}")

    def test_host_to_host_across_vxlan(self):
        self.assertTrue(wait_for(lambda: ping("host1", H2), 30), "host1 -> host2 failed")
        self.assertTrue(ping("host2", H1), "host2 -> host1 failed")

    def test_type2_mac_routes_learned(self):
        ping("host1", H2)
        def check():
            macs = vtysh_json("leaf1", f"show evpn mac vni {VNI}").get("macs", {})
            kinds = {m.get("type") for m in macs.values()}
            return {"local", "remote"} <= kinds
        self.assertTrue(wait_for(check, 20), "leaf1 should hold a local and a remote MAC")


class T3Mtu(unittest.TestCase):
    def test_full_size_frame_fits(self):
        # 1450 host MTU - 28 bytes IP+ICMP = 1422 payload, must pass with DF set
        self.assertTrue(ping("host1", H2, size=1422, dont_fragment=True), "1422-byte DF ping failed")

    def test_oversize_frame_blocked(self):
        # Negative test: bigger than the host MTU with DF must fail, not fragment silently
        self.assertFalse(ping("host1", H2, size=1500, dont_fragment=True, count=1),
                         "1500-byte DF ping should fail")


class T4Failover(unittest.TestCase):
    def test_spine_failure_keeps_traffic(self):
        compose("stop", "spine1")
        try:
            self.assertTrue(wait_for(lambda: ping("host1", H2, count=1), 30, interval=0.2),
                            "traffic did not survive spine1 failure")
            self.assertTrue(wait_for(lambda: evpn_peers_up("leaf1") == 1, 20),
                            "leaf1 should keep exactly one EVPN session")
        finally:
            compose("start", "spine1")
            # a restarted container gets new bridge ports with hairpin back on
            subprocess.run(["sh", "scripts/fix-hairpin.sh"], check=True, capture_output=True)
        self.assertTrue(wait_for(lambda: evpn_peers_up("leaf1") == 2, 60), "spine1 did not rejoin")
        self.assertTrue(ping("host1", H2), "traffic broken after spine1 rejoined")


if __name__ == "__main__":
    unittest.main(verbosity=2)
