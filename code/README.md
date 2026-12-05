# Supporting code

Supporting project code lives here, separately from the canonical post notebooks
under `content/posts/`. A post's CMS `code_path` identifies its companion source;
follow that path rather than assuming the latest implementation matches a lesson.
Put each project directly under `code/`. Add a plain-text `description` and a
`tags` list to `metadata.yaml` using its folder name as the key. CMS sync
shows eligible files from the current Git commit in the site's
[Code tab](../README.md#browse-companion-source), even when no post is published.

## Versioned reference sources

- [Production Agentic RAG](production-agentic-rag-README.md) contains seven weekly
  upstream snapshots. Its [release manifest](production-agentic-rag-releases.json)
  maps each post to an exact upstream commit.
- [Applied AI Prototypes](applied-ai-prototypes-README.md) groups pinned prototype
  references by `AAP-n` post under `aap1` through `aap44`. Its
  [provenance manifest](applied-ai-prototypes-provenance.json) records file
  checksums, omissions and posts whose implementation is still unavailable.
  AAP-44's [local guide](aap44/README.md) also documents a
  separately pinned external `workflow-slm` reference and its own manifest.

Keep imported reference trees unchanged, including their licenses. Document
provenance and release mappings in each project's guide and manifest. Put
adaptations or experiments in a separately named directory and describe how they
differ from the reference source.

## Running project code

Read the selected project's guide and release-specific instructions first.
Use its own dependencies and Python environment. Atlas's root tests and
formatters exclude `code/`; validate changes in the relevant project environment.

Keep local credentials and runtime data out of Git. Review upstream examples
before starting services: development credentials, published ports, shared
volumes and reset commands may be unsuitable for a public host or an existing
local installation. Follow the project guide for isolation and cleanup rather
than assuming different releases can run together safely.

### Python environments

Atlas has its own root `.venv`. Each runnable Python project under `code/`
uses its own `.venv`, created on demand by uv. Reference-only folders and
Docker-only runs don't need a local environment. Leave `UV_PROJECT_ENVIRONMENT`
unset so projects don't accidentally share an install.

For an existing project with a `uv.lock`, follow its guide and run
`uv sync --locked` or `uv run --locked ...` from its directory. To create a new
project, run this from the Atlas root:

```sh
uv init --no-workspace --vcs none code/my-example
cd code/my-example
uv add httpx
uv run --locked python main.py
```

Commit the manifest and lockfile, not the `.venv`. Add `--lib` to `uv init`
if the project needs an importable package, for example to share helpers with
a notebook. Add `ipykernel` only to projects that need a notebook kernel.
For a new project, run this from its directory:

```sh
uv add --group notebook ipykernel
uv run --locked --group notebook python -m ipykernel install \
  --user --name atlas-my-example --display-name "Python (my-example)"
```

For a project that already declares `ipykernel`, follow its guide rather
than adding the dependency again. Include `--group notebook` when syncing a
project with that group if you want to keep its kernel installed. Point the
post's `code_path` at the project that provides its companion code.
From the Atlas root, use
`uv run at notebook run <post-id> --kernel atlas-my-example` when the notebook
needs it. Notebook cells can import helpers from the installed project package
without changing `sys.path`.

Keep imported projects and their original lockfiles unchanged. Follow the
[RAG release guide](production-agentic-rag-README.md#reading-and-running-a-week)
for that course. Docker-only runs don't need a sandbox-side Python install.
