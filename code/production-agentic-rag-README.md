# Production Agentic RAG: weekly source snapshots

These weekly source snapshots come from [Jam With AI's course
repository](https://github.com/jamwithai/production-agentic-rag-course). Each
folder contains the tracked tree for its release, including the upstream README,
notebooks, lockfile, tests, assets, and MIT `LICENSE`. Atlas sanitizes credential
examples in the files listed below. There are no nested Git repositories or
submodules.

The [release manifest](production-agentic-rag-releases.json) records exact commit IDs and post IDs.
The commits, rather than the movable tags or `main`, define these snapshots.

The upstream Week 5 README contains unresolved conflict markers. These and
upstream whitespace issues are preserved for fidelity; `git diff --check` on
the initial import reports them. They are not local merge conflicts.

| Post | Local source | Upstream release |
| --- | --- | --- |
| Week 1: infrastructure | [`production-agentic-rag-week1/`](production-agentic-rag-week1/) | [week1.0](https://github.com/jamwithai/production-agentic-rag-course/releases/tag/week1.0) |
| Week 2: ingestion | [`production-agentic-rag-week2/`](production-agentic-rag-week2/) | [week2.0](https://github.com/jamwithai/production-agentic-rag-course/releases/tag/week2.0) |
| Week 3: keyword search | [`production-agentic-rag-week3/`](production-agentic-rag-week3/) | [week3.0](https://github.com/jamwithai/production-agentic-rag-course/releases/tag/week3.0) |
| Week 4: hybrid search | [`production-agentic-rag-week4/`](production-agentic-rag-week4/) | [week4.0](https://github.com/jamwithai/production-agentic-rag-course/releases/tag/week4.0) |
| Week 5: generation | [`production-agentic-rag-week5/`](production-agentic-rag-week5/) | [week5.0](https://github.com/jamwithai/production-agentic-rag-course/releases/tag/week5.0) |
| Week 6: caching and observability | [`production-agentic-rag-week6/`](production-agentic-rag-week6/) | [week6.0](https://github.com/jamwithai/production-agentic-rag-course/releases/tag/week6.0) |
| Week 7: agents | [`production-agentic-rag-week7/`](production-agentic-rag-week7/) | [week7.0](https://github.com/jamwithai/production-agentic-rag-course/releases/tag/week7.0) |

## Reading and running a week

Use the folder matching the post. Later releases retain earlier tutorial
notebooks, but their application code has changed; an old notebook inside
`production-agentic-rag-week7/` is not a substitute for the Week 1 source. Compare adjacent folders
when explaining how an implementation evolves:

```sh
git diff --no-index code/production-agentic-rag-week1/src \
  code/production-agentic-rag-week2/src
```

Exit status 1 from that command means differences were found.

Run the Docker lab from the selected weekly directory, not from the Atlas root:

```sh
cd code/production-agentic-rag-week1
# First setup only; do not overwrite an existing local .env.
cp -n .env.example .env
docker compose --project-name rag-week1 config --quiet
docker compose --project-name rag-week1 up --build -d
```

The Docker lab needs no sandbox-side venv. For Python-only work, copy the
selected release and run `uv sync --locked` in the copy. This keeps the
local `.venv` out of the Docker build context and leaves the pinned source
and lockfile unchanged. Run only one course stack at a time: published
ports and explicit container names can conflict despite different Compose
project names. Stop the current stack with
`docker compose --project-name rag-week1 down` before changing weeks; do not
routinely add `--volumes`, which deletes stored state. Review
volume reuse and schema/model compatibility before starting another release.
The upstream instructions include development credentials, exposed services,
and sometimes destructive reset commands; do not treat them as public-host
deployment guidance. No Docker stack was executed as part of importing these
snapshots.

## Provenance and changes

The snapshots were copied with `git archive <commit>` from the commits in
`production-agentic-rag-releases.json`. To reproduce an import, clone the upstream repository outside
Atlas, fetch the matching tag, confirm its peeled commit with
`git rev-parse 'week1.0^{commit}'`, and archive the manifest's exact commit into a
new empty directory. Compare the result before replacing anything; never
overwrite local experiments or `.env` files. Preserve each release's license.

Atlas replaced credential values in the following files for the companion
source browser.

| Releases | File | Credential examples |
| --- | --- | --- |
| Weeks 1–7 | `airflow/dags/hello_world_dag.py` | PostgreSQL password |
| Weeks 1–7 | `notebooks/week1/week1_setup.ipynb` | PostgreSQL password and Airflow admin password where shown, including saved output |
| Week 6 | `notebooks/week4/week4_hybrid_search.ipynb` | Jina API key and PostgreSQL connection examples |
| Week 7 | `compose.yml` | PostgreSQL password and initial Langfuse admin password |

The Airflow DAG and setup notebook read `POSTGRES_PASSWORD` from the
environment of the process running the example. Set it to the password
configured for that week's database when running those examples. Week 7 Compose
also accepts `POSTGRES_PASSWORD` and `LANGFUSE_INIT_USER_PASSWORD` from the local
environment.

Put new adaptations in a separately named project directory and document how
they differ from upstream.
Root Atlas tests/formatters exclude these imported projects; run the upstream
tests from the appropriate isolated project environment when needed. The
committed `.env.test` files in Weeks 3–7 are upstream test fixtures, not local
credentials; actual `.env` files remain ignored.
