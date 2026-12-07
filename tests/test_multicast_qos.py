"""Multicast (PIM-SM, IGMP) and QoS (DSCP, priority queue) tests.

Run with:  python3 -m unittest -v tests.test_multicast_qos
Needs the fabric from ./scripts/up.sh.
"""
import subprocess
import time
import unittest

from tests.fabric import iperf_lost_total, sh, sh_bg, vtysh_json, wait_for

LEAVES = ["leaf1", "leaf2"]
RP = "10.0.0.1"
SRC = "172.32.1.10"
H2 = "10.10.10.102"


def pim_neighbors(node):
    data = vtysh_json(node, "show ip pim neighbor")
    return sum(len(v) for v in data.values() if isinstance(v, dict))


class TM5Multicast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The failover test restarts spine1, which is the RP. Wait for PIM to
        # re-form on every switch before sending, like the other tests wait for BGP.
        for node in ("leaf1", "leaf2", "spine1", "spine2"):
            if not wait_for(lambda: pim_neighbors(node) == 2, 60):
                raise AssertionError(f"{node}: PIM did not converge")

    def tearDown(self):
        for n in ("mcrcv", "mcsrc"):
            sh(n, "pkill iperf; pkill tcpdump; true", check=False)

    def test_pim_neighbors_on_leaves(self):
        for leaf in LEAVES:
            self.assertTrue(wait_for(lambda: pim_neighbors(leaf) == 2, 30),
                            f"{leaf}: expected 2 PIM neighbours (one per spine)")

    def test_rp_is_spine1(self):
        for leaf in LEAVES:
            rp = vtysh_json(leaf, "show ip pim rp-info")
            self.assertIn(RP, rp, f"{leaf}: RP {RP} not known")
            self.assertEqual(rp[RP][0]["group"], "239.0.0.0/8")

    def test_igmp_join_and_delivery(self):
        sh_bg("mcrcv", "iperf -s -u -B 239.1.1.1 > /tmp/mc.log 2>&1")
        self.assertTrue(wait_for(lambda: "239.1.1.1" in sh("leaf2", "vtysh -c 'show ip igmp groups'").stdout, 20),
                        "leaf2 did not see the IGMP join")
        # Keep sending 3-second bursts for up to ~80 s. Normally the first burst
        # arrives. Right after the failover test restarts spine1 (the RP), leaf1 is
        # still in register suppression from the old RP and stays silent until its
        # Register-Stop timer runs out (up to 60 s). See README, "Finding 2".
        for _ in range(16):
            sh("mcsrc", "iperf -c 239.1.1.1 -u -T 8 -t 3 -b 1M -l 1000")
            time.sleep(2)
            log = sh("mcrcv", "cat /tmp/mc.log").stdout
            if "Lost/Total" in log and "(" in log.split("Lost/Total")[-1]:
                break
        # The tree is built. Judge loss on one more, clean burst (its report is last).
        sh("mcsrc", "iperf -c 239.1.1.1 -u -T 8 -t 3 -b 1M -l 1000")
        time.sleep(2)
        lost, total = iperf_lost_total(sh("mcrcv", "cat /tmp/mc.log").stdout)
        self.assertGreater(total, 300, "receiver got too few datagrams")
        self.assertLessEqual(lost / total, 0.02, f"multicast loss {lost}/{total}")
        mroute = sh("leaf2", "vtysh -c 'show ip mroute'").stdout
        self.assertIn(SRC, mroute, "leaf2 should hold an (S,G) entry for the source")

    def test_no_join_no_delivery(self):
        # Negative test: nobody joined 239.1.1.2, so leaf2 must not forward it
        sh_bg("mcrcv", "timeout 6 tcpdump -n -i eth0 -c 1 dst 239.1.1.2 > /tmp/neg.log 2>&1")
        time.sleep(1)
        sh("mcsrc", "iperf -c 239.1.1.2 -u -T 8 -t 2 -b 1M -l 1000")
        time.sleep(5)
        out = sh("mcrcv", "cat /tmp/neg.log").stdout
        self.assertIn("0 packets captured", out, "unjoined group leaked to the receiver")


class TQ6Qos(unittest.TestCase):
    def congest(self, mode):
        """Run 40 Mbit/s best effort + 4 Mbit/s EF through leaf2's 20 Mbit/s port."""
        sh("leaf2", f"sh /qos.sh {mode} >/dev/null")
        sh("host2", "pkill iperf; true", check=False)
        sh_bg("host2", "iperf -s -u -p 5001 >/dev/null 2>&1")
        sh_bg("host2", "iperf -s -u -p 5002 >/dev/null 2>&1")
        time.sleep(1)
        sh("host1", "iperf -c 10.10.10.102 -u -p 5001 -b 40M -l 1200 -t 5 > /tmp/be.c 2>&1 & "
                    "iperf -c 10.10.10.102 -u -p 5002 -b 4M -l 1200 -t 5 -S 0xb8 > /tmp/ef.c 2>&1; wait")
        be = iperf_lost_total(sh("host1", "cat /tmp/be.c").stdout)
        ef = iperf_lost_total(sh("host1", "cat /tmp/ef.c").stdout)
        return be, ef

    def tearDown(self):
        sh("leaf2", "sh /qos.sh on >/dev/null")
        sh("host2", "pkill iperf; true", check=False)

    def test_dscp_copied_to_outer_header(self):
        cap = subprocess.Popen(
            ["docker", "run", "--rm", "--net", "container:evpn-leaf2-1", "--cap-add", "NET_ADMIN",
             "--cap-add", "NET_RAW", "evpn-host:latest", "timeout", "10", "tcpdump", "-n", "-i", "any",
             "-c", "1", "udp port 4789 and (ip[1] & 0xfc) = 0xb8"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(3)
        sh("host1", f"ping -c 3 -Q 0xb8 {H2}")
        out, _ = cap.communicate(timeout=15)
        self.assertIn("1 packet captured", out, "no VXLAN packet carried DSCP 46 in the outer header")

    def test_ef_protected_under_congestion(self):
        (be_lost, be_total), (ef_lost, ef_total) = self.congest("on")
        self.assertGreater(be_lost / be_total, 0.2, "link was not congested, test proves nothing")
        self.assertLessEqual(ef_lost / ef_total, 0.02, f"EF lost {ef_lost}/{ef_total} with QoS on")

    def test_without_qos_ef_suffers(self):
        # Control: same load, one FIFO queue. EF must lose packets, proving QoS is what saves it.
        _, (ef_lost, ef_total) = self.congest("off")
        self.assertGreater(ef_lost / ef_total, 0.10, f"EF only lost {ef_lost}/{ef_total} without QoS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
