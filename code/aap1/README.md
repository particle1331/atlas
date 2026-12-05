# AAP-1: LLM Calls as Software Components

Treat LLM requests as fallible software operations and distinguish response validity, task correctness and repeatability.

**Root-relative project:** `code/aap1`

**Status:** Pinned upstream reference examples are available below. No lesson-specific adaptation or measured result has been added.

Imported reference examples are not a completed lesson implementation; all assigned authoring gaps remain open.

## Imported references

- [`reference/non-deterministic/`](reference/non-deterministic/)
- [`reference/evals/`](reference/evals/)

Source commit: `678d9d0b579a72113c94a2d2f57671fd9f7f2a56`. The [project manifest](../applied-ai-prototypes-provenance.json) records the selected files, checksums and environment-file omission. The [course plan](../../.atlas/plans/applied-ai-prototypes.md) contains AAP-1's outline and open gaps.

## Project and notebook setup

From the Atlas root, install the standalone project into `code/aap1/.venv`:

```sh
cd code/aap1
uv sync --locked
```

From `code/aap1`, install the optional notebook dependencies and manually
register the project's Jupyter kernel:

```sh
uv run --locked --group notebook python -m ipykernel install \
  --user --name atlas-aap1 --display-name "Atlas: AAP-1"
```

Use `uv sync --locked --group notebook` for subsequent syncs that should keep
the notebook dependencies installed.

Select **Atlas: AAP-1** in Jupyter, or pass `atlas-aap1` explicitly when running
the notebook from the Atlas root:

```sh
uv run at notebook run aap-1-llm-calls-as-software-components --kernel atlas-aap1
```

## Later implementation and execution

Keep `reference/` unchanged. Put reusable notebook helpers in `src/aap1/`;
uv installs that package in editable mode for the `atlas-aap1` kernel.
For example, after adding `src/aap1/helpers.py`, use
`import aap1.helpers` in the notebook. Keep other authored experiments
separate from `reference/`. Review upstream source before execution and use a
disposable checkout for mutating or code-generation examples.

No prototype, nested test, API request or generated code was run during import. Existing saved outputs are upstream artifacts, not reproduced results or proof that the example is safe/correct.
