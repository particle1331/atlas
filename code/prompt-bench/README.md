# PromptBench

PromptBench is a standalone Flet workbench for projects that label each document against several indicators. In the IT help-desk demo, the ticket thread is evidence of how support handled the work: how it triaged the issue, communicated with the requester, and followed through. The same indicators organize the downstream rubrics and evaluations.

## Start

With [uv](https://docs.astral.sh/uv/) installed, run these commands from the
Atlas repository root inside the sandbox:

```bash
cd code/prompt-bench
uv run --locked python app.py --web
# Or open the native desktop app:
uv run --locked python app.py
```

The web app listens at `http://127.0.0.1:8550` by default. uv installs into
this project's `.venv`, separate from the Atlas CLI. See
[project Python environments](../README.md#python-environments).

The default demo includes eight synthetic IT help-desk tickets with initial reports, replies, internal notes, and handoffs. It scores the support team’s handling, not the quality of the requester’s report or just whether an issue was fixed. Each indicator comes with a sample rubric:

- **Triage Quality:** Did support clarify or use the relevant symptoms and business impact, then prioritize or route the issue appropriately?
- **Communication Quality:** Did support give the requester a clear and respectful response, with useful guidance or expectations where warranted?
- **Resolution and Follow-Through:** Did support verify the fix before closing, or leave a concrete next action, responsible owner, and update window if the issue was still open?

Six tickets have labels and explanations for all three indicators; the other two are available for practice.

Each SQLite workspace is one project. Set `PROMPT_LAB_DB=/path/to/workspace.sqlite3` to select it. The `PROMPT_LAB_*` settings and default database location are unchanged by the rename, so existing workspaces still open. The default location is `$XDG_DATA_HOME/prompt-lab/workspace.sqlite3` (or `~/.local/share/prompt-lab/workspace.sqlite3`). To try the IT demo without touching your existing project, start it with a new database:

```bash
PROMPT_LAB_SEED=it PROMPT_LAB_DB=./it-tickets.sqlite3 \
  uv run --locked python app.py --web
```

`PROMPT_LAB_SEED` only affects a new database: `it` is the default, `supplier` loads the original supplier-reporting demo, and `0` starts an empty project.

Upgrading from the old one-label version? Stop all old editor and labeler processes and back up the SQLite file first. The next editor launch migrates the existing labels, explanations, rubric, versions, and runs to one indicator. The old app does not support the migrated database.

## Workflow

1. **Project** — Name the project, upload its document set, and add each indicator with a name and a description that tells experts what to look for. Upload up to 20 UTF-8 `.txt` or `.md` files at a time, up to 256 KiB each. You can also paste a document or import pasted CSV/JSON with `title` and `text` fields.
2. **Documents** — Use **Previous**, **Next**, or the searchable document jump. In the source pane, use **+ Note** for a whole passage or select text and choose **Note selection** for a specific excerpt. On the right, label each indicator **Yes**, **No**, or **N/A**, with an optional explanation, then choose **Save labels**. On a narrow screen, switch between **Source** and **Indicators**. **Unlabeled** is distinct from N/A: it excludes that document from scoring **for that indicator**, not for the whole project. Neither passage notes nor label explanations go to the model.
3. **Rubric** — Choose an indicator, write atomic questions, then wire them into gates. Questions are Yes/No by default. Turn on **Nullable** and fill in **N/A when** if the question can be out of scope. Use **Output** next to **Add node** to choose the question or gate whose result becomes the indicator label. Each indicator has its own draft and versions. Incomplete drafts can be saved; versions and runs need a complete acyclic graph with all nodes contributing to its output.
4. **Evaluation** — Choose an indicator and score its draft or a committed version against that indicator’s ground truth. Inspect expected labels, predictions, and node-level answers. Every successful run retains the exact rubric, rendered system prompts, and expected labels used. The history is separate per indicator. Compare scores using the same labeled documents and evaluator configuration.

### Document splits and rubric runs

Assign splits in **Documents**. Use **Train** for developing prompts and examples, **Validation** for comparing rubrics, **Test** for held-out documents, and **Unassigned** for documents you haven’t split yet. Assignments apply to the document across indicators. Existing workspaces start with their current documents unassigned; no labels or prior runs are removed.

- **Quick test** in the Rubric workbench lets you search for and select up to five documents labeled for the current indicator. Use it to spot-check the draft, including unsaved edits. Quick tests do not change the draft or appear in Evaluation history. Held-out Test documents are not available here.
- **Run validation** evaluates every labeled Validation document for the current indicator in the background and records the completed run in Evaluation. It excludes unlabeled documents and other splits. The leaderboard compares runs that used the same evaluator, documents, and expected labels as the latest validation run; other runs remain in history. In-progress runs do not survive an app restart.

To try the IT demo, run **Evaluation** on the working draft for one of the indicators, then inspect document-level disagreements and node answers. The offline matcher is a starting point for trying the workflow, not a measure of how well the written prompts work.

### Gate semantics

| Node | Result |
| --- | --- |
| Question | Yes or No by default. Nullable questions can also return N/A under their **N/A when** rule. |
| AND | No when any input is No; Yes when all are Yes; otherwise N/A. |
| OR | Yes when any input is Yes; No when all are No; otherwise N/A. |
| IF / THEN / ELSE | **Yes** uses THEN, **No** uses ELSE, and **N/A** returns N/A directly. Both branches default to **N/A**. Either branch can use a node's result or a **Yes**, **No**, or **N/A** constant, shown as a colored pill in the dropdown. |

A nullable question or a gate that can return N/A can be the **IF condition**. When it returns N/A, neither branch determines the output. Evaluation still records answers from both branches for inspection. Older two-input rules keep their N/A default for ELSE. Historical runs are unchanged.

### Use a model

By default, the **Demo keyword matcher** runs entirely offline. The orange **Offline Demo** box identifies demo evaluations and their saved results. To edit the demo keywords, launch with `OFFLINE_DEMO=true`; this reveals the **Offline Demo Only** box in the rubric editor. The flag does not select an evaluator. The matcher looks for comma-separated phrases, ignoring case. For nullable questions, **N/A demo terms** are checked before the Yes terms. Changing prompt wording (including **N/A when**) does not change keyword matching; use a model to measure real prompt changes.

#### DeepSeek

The preset uses the Week 1 notebook’s `https://api.deepseek.com` base URL, `deepseek-flash` model, and `DEEPSEEK_API_KEY` variable. Set the key in your shell, or put `DEEPSEEK_API_KEY=...` in a private `.env` in this project and add `--env-file .env` before `python`. Then launch:

```bash
PROMPT_LAB_PROVIDER=deepseek uv run --locked python app.py --web
```

Open **Evaluation**, choose an indicator, select **Working draft**, and run it. Thinking is off by default for a faster first run. Set `PROMPT_LAB_DEEPSEEK_THINKING=1` to use low-effort thinking as in the notebook. PromptBench uses the final `content` for classification; it does not log `reasoning_content`. Set `PROMPT_LAB_MODEL` to override the model ID.

#### Other OpenAI-compatible endpoints

```bash
PROMPT_LAB_MODEL=your-model \
PROMPT_LAB_BASE_URL=http://127.0.0.1:11434/v1 \
uv run --locked python app.py --web
```

Set `PROMPT_LAB_API_KEY` in your shell if the endpoint needs it. With a model set and no base URL specified, requests go to `https://api.openai.com/v1`. The selected endpoint receives the rubric question and guidance as a system prompt and the document text as a separate user message. Only opt in with data and endpoints approved for that use. Scoring sends one request per question per labeled document. The app does not search for or rewrite prompts automatically.

### Labeler-only mode

```bash
PROMPT_LAB_ROLE=labeler uv run --locked python app.py --web --port 8551
```

Initialize the database once as an editor. Point both processes at the same `PROMPT_LAB_DB` to work on the same documents and ground truth. The labeler process can read documents and indicator definitions, save labels, and work with passage notes; it cannot import data, edit indicators, view prompts, manage versions, run evaluations, or access project settings through the app. This is launch-time access control for a trusted local environment, not per-user authentication. Do not give labelers direct access to the SQLite file or an editor process if the prompts must be private. Do not expose either web process publicly without adding real authentication and authorization.

## Test

```bash
uv run --locked python -m unittest discover -s tests -v
```
