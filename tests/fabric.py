"""Small helpers to run commands in the lab containers."""
import json
import subprocess
import time

PROJECT = "evpn"


def sh(node, cmd, check=True):
    r = subprocess.run(["docker", "exec", f"{PROJECT}-{node}-1", "sh", "-c", cmd],
                       capture_output=True, text=True, timeout=60)
    if check and r.returncode != 0:
        raise RuntimeError(f"{node}: {cmd}\n{r.stdout}{r.stderr}")
    return r


def vtysh_json(node, show):
    out = sh(node, f"vtysh -c '{show} json'").stdout
    return json.loads(out or "{}")


def ping(src, dst, size=56, dont_fragment=False, count=3):
    df = "-M do " if dont_fragment else ""
    # alpine ping is busybox; use iputils-style flags only when available
    return sh(src, f"ping -c {count} -W 1 -s {size} {df}{dst}", check=False).returncode == 0


def wait_for(fn, timeout=60, interval=1):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception as e:  # keep polling while the fabric converges
            last = e
        time.sleep(interval)
    if last:
        raise last
    return False


def compose(*args):
    subprocess.run(["docker", "compose", "-p", PROJECT, *args], check=True,
                   capture_output=True, text=True)


def sh_bg(node, cmd):
    """Start a command in the background inside a lab container."""
    subprocess.run(["docker", "exec", "-d", f"{PROJECT}-{node}-1", "sh", "-c", cmd], check=True)


def iperf_lost_total(text):
    """Return (lost, total) datagrams from the last iperf2 UDP report line."""
    import re
    hits = re.findall(r"(\d+)/\s*(\d+)\s+\(", text)
    if not hits:
        raise ValueError("no iperf loss report found:\n" + text)
    lost, total = hits[-1]
    return int(lost), int(total)
