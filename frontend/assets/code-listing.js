document.addEventListener("DOMContentLoaded", () => {
  const search = document.getElementById("code-folder-search");
  const controls = document.getElementById("code-folder-controls");
  if (!search || !controls) return;

  const tagFilter = document.getElementById("code-tag-filter");
  const rows = [...document.querySelectorAll("#code-folder-list tbody tr")];
  const empty = document.getElementById("code-folder-empty");
  const names = rows.map((row) => row.querySelector("th").textContent.toLowerCase());
  const tags = rows.map((row) => new Set(
    [...row.querySelectorAll("[data-code-tag]")].map((badge) => badge.textContent),
  ));
  const update = () => {
    const query = search.value.trim().toLowerCase();
    const tag = tagFilter?.value;
    let found = false;
    rows.forEach((row, index) => {
      row.hidden = !names[index].includes(query) || (!!tag && !tags[index].has(tag));
      found ||= !row.hidden;
    });
    empty.hidden = found;
  };
  search.addEventListener("input", update);
  tagFilter?.addEventListener("change", update);
  controls.hidden = false;
  update();
});
