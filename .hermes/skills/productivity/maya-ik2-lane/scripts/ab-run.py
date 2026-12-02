#!/usr/bin/env python3
"""Run one A/B variant on GPU 1 (idle twin of the lane card): boot the server stack, warm up,
three fixed 500-token generations, report tok/s from the engine's own `done:` lines.
Also sets the card's power limit per run (needs --cap-add SYS_ADMIN inside the container).
usage: ab-run.py <variant> <power_w> [extra_tag]   (variants: see mk_variants.py)
"""
import json, subprocess, sys, time, urllib.request, re
from pathlib import Path

variant, power = sys.argv[1], int(sys.argv[2])
tag = sys.argv[3] if len(sys.argv) > 3 else ""
REPO = "/home/nils/projects/github/alesha-pro/maya-inkling-mini"
SCRATCH = str(Path(__file__).parent)   # cfg-<variant>.json + logs land next to the scripts
LOG = f"{SCRATCH}/ab-{variant}-{power}w.log"
key = [l.split("=", 1)[1].strip() for l in open(f"{REPO}/.env") if l.startswith("MAYA_API_KEY")][0]

def sh(cmd): return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout

# power the card (container sees only GPU 1 -> its device 0)
out = sh('docker run --rm --gpus "device=1" --cap-add SYS_ADMIN --entrypoint sh maya-ik2:local '
         f'-c "nvidia-smi -pl {power} -i 0 2>&1"').strip()
if "All done" not in out and "power limit" not in out.lower():
    print(f"POWER SET FAILED: {out}"); sys.exit(2)

srv = subprocess.Popen(
    f'docker run --rm --gpus "device=1" -p 127.0.0.1:19999:19999 '
    f'-v {REPO}/models:/opt/maya/models:ro -v {REPO}/ik2:/opt/maya/ik2 '
    f'-v {SCRATCH}:/probe --entrypoint sh maya-ik2:local '
    f'-c "cd /opt/maya && exec /opt/maya/.venv/bin/python serve/server.py --engine maya '
    f'--config /probe/cfg-{variant}.json --host 0.0.0.0 --port 19999 > /probe/{LOG.split(chr(47))[-1]} 2>&1"',
    shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def ready():
    try:
        return urllib.request.urlopen("http://127.0.0.1:19999/health", timeout=3).status == 200
    except Exception: return False

t0 = time.time()
while time.time() - t0 < 600 and not ready(): time.sleep(3)
if not ready():
    print("BOOT TIMEOUT"); print(sh(f"tail -20 {LOG}")); srv.terminate(); sys.exit(3)

PROMPT = ("Write a long, detailed 500-word essay about the history of lighthouses: "
          "ancient Alexandria, 18th-century Scotland, modern automation. Be vivid and thorough.")
def gen():
    body = json.dumps({"model": "inkling-2-mini", "messages": [{"role": "user", "content": PROMPT}],
                       "max_tokens": 500, "temperature": 0}).encode()
    req = urllib.request.Request("http://127.0.0.1:19999/v1/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=600))
    return time.time() - t, r["usage"]["completion_tokens"]

for _ in range(2): gen()          # warmup, discarded
res = [gen() for _ in range(3)]   # measured

srv.terminate(); srv.wait(timeout=60)
done = re.findall(r"done: (\d+) tokens in (\d+) s \(([\d.]+) tok/s\)", sh(f"cat {LOG}"))
meas = done[-3:] if len(done) >= 3 else done
print(f"RESULT {variant} @{power}W {tag}: client {['%.1f' % (n / t) for t, n in res]} tok/s "
      f"| engine {[d[2] for d in meas]} tok/s | n={[d[0] for d in meas]}")
