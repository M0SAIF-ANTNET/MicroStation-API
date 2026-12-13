# Demo: evaluate the pipeline before company data

This folder is the "prove it works" step. It runs the pipeline on ten example prompts, with
synthetic expectations, and prints a pass/fail table.

```bash
python demo/evaluate.py                     # rule-based planner, no model, no network
python demo/evaluate.py --store fixtures    # also use the synthetic historical drawings as context
python demo/evaluate.py --planner ollama --model qwen2.5-coder:7b   # your local model
```

Output: `demo/results/latest.json` and `demo/results/latest.md`.

## Retrieval, not training

The first version improves answers by **retrieving similar approved drawings** and showing them to
the planner. It does not train or fine-tune a model. That matters for a first demo:

* nothing leaves the machine and no GPU is needed;
* an engineer can see which past drawing was used (`context_used` in the result);
* new drawings help the very next request, with no training run.

Fine-tuning is a later decision, and it would need a curated approved set and a review process. The
distinction is written up in [../docs/retrieval.md](../docs/retrieval.md).

## Data: synthetic by default, public only when licensed

* The ten prompts and their expectations are authored here: no third-party data, nothing to license.
* `backend/retrieval/fixtures/historical_projects/` holds three synthetic "old projects".
* Public CAD data is **not** vendored in this repo. `public_examples/README.md` lists sources whose
  licence allows reuse, with instructions to fetch them separately, on a connected machine, into a
  folder that never enters git.

The demo is separate from the company deployment: it uses its own temporary job folder and its own
in-memory index, and it never touches `jobs/`, `logs/` or the configured store.
