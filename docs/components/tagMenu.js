// A collapsible checkbox group that behaves as an Observable Framework
// custom input: it exposes a `value` property (the checked items) and
// dispatches an "input" event whenever that value changes, so it can be
// used directly with `view(tagMenu(...))` or `Generators.input(...)`.
export function tagMenu(tags, {
  label = "",
  value = [],
  groupOf = () => "",
  groupOrder = [""],
  showActions = false,
  formatSummary = null
} = {}) {
  const selected = new Set(value);

  const details = document.createElement("details");
  details.className = "saps-tag-menu";

  const summary = document.createElement("summary");
  details.append(summary);

  const panel = document.createElement("div");
  panel.className = "saps-tag-menu__panel";
  details.append(panel);

  const inputs = [];

  const updateSummary = () => {
    const checkedCount = inputs.filter((input) => input.checked).length;
    if (formatSummary) {
      summary.textContent = formatSummary(checkedCount, inputs.length);
    } else {
      summary.textContent = checkedCount > 0 ? `${label} (${checkedCount})` : label;
    }
  };

  const emit = () => {
    updateSummary();
    details.dispatchEvent(new Event("input", {bubbles: true}));
  };

  if (showActions) {
    const actions = document.createElement("div");
    actions.className = "saps-tag-menu__actions";
    const selectAllBtn = document.createElement("button");
    selectAllBtn.type = "button";
    selectAllBtn.className = "saps-tag-menu__action";
    selectAllBtn.textContent = "All";
    selectAllBtn.addEventListener("click", () => {
      for (const input of inputs) input.checked = true;
      emit();
    });
    const clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.className = "saps-tag-menu__action";
    clearBtn.textContent = "None";
    clearBtn.addEventListener("click", () => {
      for (const input of inputs) input.checked = false;
      emit();
    });
    actions.append(selectAllBtn, clearBtn);
    panel.append(actions);
  }

  const groups = new Map(groupOrder.map((name) => [name, []]));
  for (const tag of tags) {
    const name = groupOf(tag);
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(tag);
  }

  for (const [name, groupTags] of groups) {
    if (!groupTags.length) continue;
    const section = document.createElement("div");
    section.className = "saps-tag-menu__section";
    if (name) {
      const heading = document.createElement("div");
      heading.className = "saps-tag-menu__section-label";
      heading.textContent = name;
      section.append(heading);
    }
    for (const tag of groupTags) {
      const item = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = tag;
      input.checked = selected.has(tag);
      input.addEventListener("change", emit);
      item.append(input, document.createTextNode(tag));
      section.append(item);
      inputs.push(input);
    }
    panel.append(section);
  }

  updateSummary();

  // Close open dropdown when clicking outside it.
  if (typeof document !== "undefined") {
    document.addEventListener("click", (event) => {
      if (details.open && !details.contains(event.target)) {
        details.open = false;
      }
    });
  }

  Object.defineProperty(details, "value", {
    get() {
      return inputs.filter((input) => input.checked).map((input) => input.value);
    },
    set(newValue) {
      const set = new Set(newValue);
      for (const input of inputs) input.checked = set.has(input.value);
      updateSummary();
    }
  });

  return details;
}
