import pytest
from test_cms import invoke, store, workspace  # noqa: F401 -- shared CMS fixtures

from atlas import cms
from atlas.cms_site import generate
from atlas.cms_store import document


@pytest.mark.parametrize("page", ["posts", "collections"])
@pytest.mark.parametrize("listing", [None, "posts/*.ipynb", []])
def test_invalid_listing_is_rejected_before_install(store, page, listing):
    generate(store, preview=True)
    projected = store.path(f"frontend/{page}.qmd")
    previous = projected.read_bytes()
    store.path(f"frontend/_cms/{page}.qmd").write_bytes(
        document({"title": page, "listing": listing}, "Listing.")
    )
    install_attempts = []

    with pytest.raises(ValueError, match="listing mapping"):
        generate(store, preview=True, before_install=lambda: install_attempts.append(True))

    assert install_attempts == []
    assert projected.read_bytes() == previous


@pytest.mark.parametrize("command", [("sync",), ("sync", "--preview"), ("build",)])
def test_explicit_projection_writes_are_rejected_during_live_preview(store, command):
    generate(store, preview=True)
    previous = store.path("frontend/posts/example.ipynb").read_bytes()
    with cms.site_lock(store, "live-preview"):
        result = invoke(store, *command, code=2)
    assert "live preview" in result.stderr.lower()
    assert store.path("frontend/posts/example.ipynb").read_bytes() == previous
