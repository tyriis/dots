#!/usr/bin/env python3
"""Build the maya-ik2 A/B variant configs for the GPU-1 bench (run alongside ab-run.py)."""
import json, copy, pathlib

BASE = json.load(open("/home/nils/projects/github/alesha-pro/maya-inkling-mini/ops/ik2-mini-local-gsq-iq3s.json"))
d = pathlib.Path(__file__).parent

def drop(cfg, flag):
    while flag in cfg["args"]:
        i = cfg["args"].index(flag); del cfg["args"][i:i+2]

v = {}
v["p2-abl"] = copy.deepcopy(BASE)                      # live config: parallel2, drafter, ablate on
c = copy.deepcopy(BASE); drop(c, "--ablate"); drop(c, "--ablate-default"); c["ablate"] = {"default": False}
v["p2-noabl"] = c
c = copy.deepcopy(BASE); drop(c, "--parallel")          # parallel1, drafter ACTIVE
v["p1-draft"] = c
c = copy.deepcopy(v["p1-draft"]); drop(c, "--draft")    # parallel1, plain
v["p1-plain"] = c

for name, cfg in v.items():
    (d / f"cfg-{name}.json").write_text(json.dumps(cfg, indent=1) + "\n")
    args = " ".join(cfg["args"])
    print(f"{name:10s} ablate={'on' if '--ablate' in cfg['args'] else 'off':3s} | {args[:100]}")
