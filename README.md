# Autonomous Visual Reasoning Agent

Compares five ways of answering questions about CLEVR images with the same vision-language model (Qwen2.5-VL) and the same tools:

| Config | System |
|---|---|
| A | Standalone VLM, one call, no tools |
| B | Fixed pipeline: detect, count, depth, spatial, then one VLM call |
| C | Agent: planner, tools and memory, **no** verifier |
| D | Full agent: planner, tools, memory and self-verification |
| E | Like D, but the planner sees only the latest tool result |

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the design decisions and the known limitations.

## 1. Install

You need Linux, Python 3.10 and an NVIDIA GPU with 24 GB (the 7B setup peaks at about 19 GB). The tests need no GPU.

```bash
python3.10 -m venv .venv          # or: uv venv --python 3.10 .venv
source .venv/bin/activate
pip install -r requirements.txt   # or: uv pip install -r requirements.txt
python -m pytest                  # a few seconds, downloads nothing
```

The model weights (about 17 GB) are downloaded from Hugging Face on first use.

## 2. Data

The official CLEVR archive is 18 GB. The script below downloads only the needed parts of it.

```bash
python scripts/download_clevr.py metadata    # val questions and scenes, about 15 MB

# Test set: 4 x 50 questions + 30 false-premise questions
python -m vra.data.prepare_clevr

# Dev set on other images, for trying out changes
python -m vra.data.prepare_clevr --out data/dev_set.json --exclude data/test_set.json \
    --per-category 10 --false-premise 10 --seed 7

python scripts/download_clevr.py images                                # images of the test set
python scripts/download_clevr.py images --test-set data/dev_set.json   # images of the dev set
```

If you already have CLEVR, skip the downloads and pass `--clevr-root /path/to/CLEVR_v1.0` to `prepare_clevr`.

## 3. Check the real models

```bash
python scripts/smoke_test.py      # all 5 configs on 3 dev questions, prints the traces
```

## 4. Run the experiments

```bash
for c in A B C D E; do
  python -m vra.run_experiment --config $c --test-set data/test_set.json \
      --out results_v2/$c.jsonl --device cuda:1 --resume
done
```

- **Two versions of the tools.** The first run (`results/`) used the raw detector. The current default (`detection.verify_with_vlm: true`) lets the VLM confirm every detected box (see "Known limitations" 1 in `docs/ARCHITECTURE.md`), and B to E see the question repeated after the tool results. Write the new run to `results_v2/` and keep the old one: it is the "raw tools" result. A's prompt did not change, so A gives the same answers in both runs.
- **Use the same GPU for all configs, and nothing else on it.** Otherwise the latencies cannot be compared. On the development machine GPU 0 drives the screen, reached 90 °C and was slowed down to less than half the speed of GPU 1.
- `--resume` skips finished questions, so after a crash you run the same command again. It refuses to continue a file made with other settings.
- Failed questions go to `<out>.errors.jsonl`, and `--resume` tries them again.
- `--settings configs/qwen3b.yaml` uses the 3B model. Give it another `--out`.
- `<out>.log` contains the tool paths and warnings.

**Expected runtime** with the 7B model on an RTX 3090, current tools. The means come from the 50 dev questions, measured while the GPU was hot (about 87 °C), so treat them as rough.

| Config | Mean per question | Range | 230 questions |
|---|---|---|---|
| A | 0.2 s | 0.2 to 0.3 s | 1 min |
| B | 4.1 s | 1.2 to 10.9 s | 15 to 20 min |
| C | 8.5 s | 1.8 to 20.8 s | 30 to 35 min |
| D | 9.9 s | 2.9 to 20.3 s | 35 to 40 min |
| E | 10.1 s | 3.0 to 22.2 s | 35 to 40 min |

## 5. Evaluate

```bash
python -m vra.eval.metrics --results results_v2/[A-E].jsonl --out results_v2/tables
python -m vra.eval.plots --results results_v2/[A-E].jsonl --out results_v2/figures
python -m vra.eval.failure_cases --results results_v2/[A-E].jsonl --n 20 --out results_v2/failures
```

- `tables/summary`, `tables/per_category` and `tables/mcnemar`, each as CSV and Markdown. The definitions are at the top of `vra/eval/metrics.py`.
- `figures/`: accuracy with confidence intervals, accuracy against latency, accuracy per category (PNG and PDF).
- `failures/`: wrong answers with their full traces.

## 6. Demo

```bash
python -m vra.app      # then open http://127.0.0.1:7860
```

Upload any image, ask a question and choose a configuration. Tick "CLEVR image" for CLEVR pictures only.

## Settings

Everything is in `configs/default.yaml`: model names, thresholds, `max_iter`, seed, device and verifier rules. Try changes on the dev set, not on the test set.

## Code map

```
vra/data/        test set, false-premise questions, answer normalisation
vra/tools/       detect, count, depth, crop, spatial, registry
vra/vlm/         VLM interface, Qwen backend, mock backend for tests
vra/agent/       memory, planner, verifier, agent loop, all prompts, JSON parsing
vra/baselines/   configs A and B
vra/eval/        metrics, plots, failure cases
vra/systems.py   the table that defines A to E
vra/question.py  small question parser used by B and by the verifier
vra/run_experiment.py, vra/app.py
```
