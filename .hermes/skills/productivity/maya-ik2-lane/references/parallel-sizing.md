# `--parallel` sizing, quants, and the GPU-1 fit probe

Verified from `src/ik2/ik2_main.cu` at v1.1.84 plus live engine boots on this host (2× RTX 3090). Trust these over the README where they disagree.

## Hard rules for `--parallel N` (N = 2–8, `kParMax`)

- **Per-slot context = `--max-context` ÷ N.** To give each of N sessions C tokens, pass `--max-context N*C` (`ctx_s = ctx / g_par`; the server rejects a request when `prompt + max_new > ctx_s`). "2 sessions at 262K" = `--parallel 2 --max-context 524288`.
- **Residency gate: refuses silently.** `--parallel` runs only on the resident path — every expert resident in VRAM on one GPU, ≥4096 positions each. Otherwise the engine prints `NOTE maya-ik2: --parallel N not taken - … one at a time` and continues with `parallel=1`. Always grep the boot log for `parallel:` / `INFO engine=` to confirm what actually took, and for the refusal NOTE.
- **Drafter is OFF whenever >1 slot decodes together**: engine prints `NOTE maya-ik2: drafting off with --parallel N`. The README's "drafter still speculates when 1 slot is decoding" is marginal at best — plan multi-slot capacity on the PLAIN tok/s column, not the DSpark column.
- `IK2_SESSION_CACHE_GB` is `--parallel 1`-only (SETTINGS.md: off with `--parallel`).

## KV VRAM cost (measured, quant-independent)

Full-attention KV for the FULL `--max-context` at f16: **16.9 GiB @ 524288** (≈ 34 KB/tok) → **~8.4 GiB at `IK2_KV=fp8`**; each +64K per-slot costs ≈ +1 GiB FP8 (×2 slots). The engine allocates the whole KV up front — boot-time VRAM is deterministic, and the boot log prints the plan (`K / V cache … GiB`, `VRAM dev=0 … weights=… kv=… pool=…`). The README's "6.7–8.9 GiB free" figures are single-slot-with-drafter, NOT valid next to multi-slot KV.

## Quant decision table (from README/docs, for the resident gate)

| Quant | Disk | Plain tok/s | Experts VRAM | Fits 2×262K (FP8 KV ~8.4 GiB)? |
|---|---:|---:|---:|---|
| UD-Q4_K_XL (current) | 17.63 GB | 124 | **14.7 GiB** | **No** — residency fails, engine refuses `--parallel` (proven) |
| GSQ-RCO IQ3_S | 11.43 GB | 125.4 | 9.2 GiB | **Yes — measured through 2×344K** (see 'IQ3_S measured ceiling') |
| GSQ-RCO IQ3_XXS | 10.61 GB | 126.5 | 8.4 GiB | Likely; same ~95% ablation as IQ3_S |
| GSQ-RCO Q2_K_XL | 9.79 GB | 128.6 | 7.8 GiB | Comfortable, but ablation only ~85% — skip if uncensored matters |
| GSQ-RCO IQ2_S | 8.98 GB | 131.2 | 7.0 GiB | Most headroom |

- Plain-decode spread across GSQ quants is ~5% — pick on quality/headroom, not speed. GSQ quants: own fitted refusal-direction bank each (~95% refusal removal except Q2_K_XL ~85%); DSpark drafter `dspark-Inkling-2-Mini-Q8_0.gguf` (~0.7 GB) shared across quants; no GSM8K published for GSQ (74/77 exists only for UD-Q4_K_XL).
- Weights: ISTA-DASLab/Inkling-2-Mini-GSQ-RCO-GGUF (quants), alesha-pro/Inkling-2-Mini-GSQ-RCO-Uncensored-GGUF (direction banks + DSpark). Configs `docs/inkling2-mini/ik2-mini-gsq-*.json` — apply the same no-`vision.model` fix as `ops/ik2-mini-local.json` before use (see SKILL.md v1.1.84 migration).

## GPU-1 fit probe (definitive, safe while the lane serves on GPU 0)

KV/weight sizing is quant-independent for a first pass — probe with the weights on disk. Boot the engine directly on GPU 1 in a throwaway container and read the printed plan:

```sh
cd ~/projects/github/alesha-pro/maya-inkling-mini
docker run --rm --gpus '"device=1"' -e IK2_KV=fp8 \
  -v $PWD/models:/opt/maya/models:ro -v $PWD/ik2:/opt/maya/ik2 \
  --entrypoint sh maya-ik2:local -c 'cd /opt/maya && (echo QUIT | \
  ./build/maya-ik2 --model models/<gguf> --max-context <N*C> --parallel <N> --serve > /tmp/e.log 2>&1 &); \
  sleep 60; grep -iE "parallel:|INFO engine=|VRAM|error|fail|not taken" /tmp/e.log'
```

Accept = `parallel: N conversations at once, C positions each` present, no `not taken` NOTE, `kv=` GiB leaves room within ~23.6 GiB total.

Engine CLI gotchas:
- **No `--help`** — unknown flags die with `maya-ik2: unknown argument <a>`. Accepted: `--model --max-context --parallel --draft --drafting --ablate{,-default,-scale,-layer} --cache-gb --chunk --ctx --gpus --kv-resident --kv-streaming --serve --serve-ik2 --threads --tokens --gen --eos --image-token --check-sampling --dump`.
- No `--tokenizer` / `--host` / `--port` flags — the tokenizer comes from GGUF metadata; the server owns host/port.
- **`IK2_KV` defaults to f16** — set `-e IK2_KV=fp8` or the probe overestimates KV 2×; check `kv=f16|fp8` in the `INFO engine=` line.
- Always bind-mount `models/` — the image has no weights and 'cannot open'/'failed to load' errors then are phantom.

## Fetching the GSQ-RCO Uncensored pack

v1.1.84's image venv has no `huggingface_hub` (setup.py `PY_PACKAGES` dropped it), so `ops/fetch-weights.sh` and the docs' `hf download` lines fail unless a host `hf` CLI exists. Plain curl works and is resumable:

```sh
cd ~/projects/github/alesha-pro/maya-inkling-mini/models
base=https://huggingface.co/alesha-pro/Inkling-2-Mini-GSQ-RCO-Uncensored-GGUF/resolve/main
mkdir -p refusal-directions
for f in Inkling-2-Mini-GSQ-RCO-IQ3_S.gguf dspark-Inkling-2-Mini-Q8_0.gguf \
         mmproj-Inkling-2-Mini-BF16.gguf refusal-directions/Inkling-2-Mini-GSQ-RCO-IQ3_S-refusal-direction.gguf; do
  [ -s "$f" ] || curl -fSL --retry 3 -C - -o "$f" "$base/$f" || echo "FETCH_ERROR $f"
done
```

Then rebuild the tokenizer from the new GGUF (SKILL.md, quant-specific tokenizer bullet). Sanity sizes: model 11.43 GB, dspark 0.4 GB, mmproj 0.64 GB, direction bank <1 MB.

## IQ3_S measured ceiling (full-stack GPU-1 probe, this host, 280 W cap)

`IK2_KV=fp8 --parallel 2 --max-context 688128` (2 slots × 344064) + `--ablate <bank> --ablate-default on`: **fits.** Boot log: `experts 8.9 GiB, dense 1.1 GiB (planar Q8_0), K/V cache 11.0 GiB … every expert stays in VRAM`, `parallel: 2 conversations at once, 344064 positions each`, `READY 344064 stop multi=2`. nvidia-smi steady ~24.1 GiB of 24.5 (**~48 MiB free**), flat under two concurrent 72K-token generations — no OOM path, but also **no room for the vision encoder (~1.3 GiB even on CPU): 2×344K is text-only. Want images → 2×262K (frees ~2.5 GiB). The upstream `ik2-mini-gsq-*.json` configs omit `IK2_KV=fp8` in their env block — add it or the KV doubles and the residency gate silently refuses `--parallel`.**

Throughput: prefill ~2,700 tok/s (matches docs); decode solo ~66–125 tok/s, two truly-concurrent slots ~75 + ~84 ≈ 160 tok/s aggregate. Plan multi-session capacity on ~80 tok/s/session, not the README's 125/231 columns.

## Measuring TRUE concurrent decode (benchmark pitfall)

N threads firing short requests do NOT overlap — each finishes in ~2 s and you measure per-request rates diluted by queueing; long prompts make it worse: wall time is prefill-bound, so `out_tokens/wall` prints prefill-rate garbage (~4 tok/s nonsense). To measure concurrent decode: stream (`"stream": true`), stagger starts (~3 s apart) so both are mid-decode together, and count delta tokens **after TTFT** per stream. Verify overlap in the engine log (`parallel=2`, batched-step lines) rather than trusting thread timing.
