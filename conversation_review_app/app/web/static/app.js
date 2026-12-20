function parseSortableValue(value, type) {
  if (type === "number") return Number(value) || 0;
  if (type === "date") {
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? 0 : parsed;
  }
  return (value || "").trim().toLowerCase();
}

function formatTableDates(root = document) {
  root.querySelectorAll("[data-time]").forEach((element) => {
    const date = new Date(element.dataset.time);
    if (!Number.isNaN(date.getTime())) {
      element.textContent = new Intl.DateTimeFormat(undefined, {
        year: "numeric", month: "short", day: "numeric",
        hour: "numeric", minute: "2-digit"
      }).format(date);
      element.title = date.toISOString();
    }
  });
}

function makeTableSortable(table) {
  const headers = table.querySelectorAll("thead th[data-sortable]");
  headers.forEach((header) => {
    header.dataset.resizable = "true";
    if (!header.querySelector("button")) {
      const label = header.textContent.trim();
      header.innerHTML = `<button type="button" aria-label="Sort by ${label}">${label}</button>`;
    }
    header.querySelector("button").addEventListener("click", () => {
      const columnIndex = header.cellIndex;
      const current = header.dataset.sortDirection;
      const direction = current === "asc" ? "desc" : "asc";
      headers.forEach((item) => delete item.dataset.sortDirection);
      header.dataset.sortDirection = direction;

      const type = header.dataset.sortType || "text";
      const rows = Array.from(table.tBodies[0]?.rows || []);
      rows.sort((left, right) => {
        const leftCell = left.cells[columnIndex];
        const rightCell = right.cells[columnIndex];
        const leftValue = parseSortableValue(leftCell?.dataset.time || leftCell?.textContent, type);
        const rightValue = parseSortableValue(rightCell?.dataset.time || rightCell?.textContent, type);
        const comparison = typeof leftValue === "number" && typeof rightValue === "number"
          ? leftValue - rightValue
          : String(leftValue).localeCompare(String(rightValue));
        return direction === "asc" ? comparison : -comparison;
      });
      rows.forEach((row) => table.tBodies[0].appendChild(row));
    });
  });
}

formatTableDates();

let goldenEditorBaseline = "";

function updateGoldenDirtyState() {
  const source = document.querySelector("#dataset-golden-source");
  const save = document.querySelector("[data-save-golden]");
  if (!source || !save) return;
  const current = document.querySelector("#dataset-golden-json")?.codeEditor?.getValue() ?? source.textContent;
  save.disabled = current === goldenEditorBaseline;
}

const MONACO_VS_PATH = "https://cdn.jsdelivr.net/npm/monaco-editor@0.52.2/min/vs";

// Read-only Monaco viewer for [data-code-view] elements. The element's text (or the
// element named by data-code-source) is the content. JSON gets folding; other text
// is shown as plain text. Editors inside closed <details> are created when opened.
function mountCodeView(element) {
  if (element.codeEditor) return;
  const details = element.closest("details");
  if (details && !details.open) {
    details.addEventListener("toggle", () => {
      if (details.open) mountCodeView(element);
    }, { once: true });
    return;
  }

  const source = element.dataset.codeSource ? document.querySelector(element.dataset.codeSource) : null;
  const value = source ? source.textContent : element.textContent;
  element.textContent = "";
  element.style.height = `${Math.min(value.split("\n").length * 19 + 12, 576)}px`;

  let language = "plaintext";
  try {
    JSON.parse(value);
    language = "json";
  } catch (error) {
    language = "plaintext";
  }

  const editable = element.hasAttribute("data-editable-code-view");
  element.codeEditor = monaco.editor.create(element, {
    value,
    language,
    theme: "vs-dark",
    readOnly: !editable,
    minimap: { enabled: false },
    automaticLayout: true,
    scrollBeyondLastLine: false,
    fontSize: 13,
  });
  if (editable && source) {
    goldenEditorBaseline = value;
    element.codeEditor.onDidChangeModelContent(() => {
      source.textContent = element.codeEditor.getValue();
      updateGoldenDirtyState();
    });
  }
}

function initCodeViews() {
  if (typeof require === "undefined") return;

  require.config({ paths: { vs: MONACO_VS_PATH } });
  require(["vs/editor/editor.main"], () => {
    document.querySelectorAll("[data-code-view]").forEach(mountCodeView);
    document.querySelectorAll("[data-json-toggle]").forEach((button) => {
      button.addEventListener("click", () => {
        const action = button.dataset.jsonToggle === "open" ? "editor.unfoldAll" : "editor.foldAll";
        document.querySelectorAll("[data-code-view]").forEach((element) => {
          element.codeEditor?.getAction(action).run();
        });
      });
    });
  });
}
initCodeViews();

document.querySelectorAll("[data-copy-json]").forEach((button) => {
  button.addEventListener("click", async () => {
    const target = document.querySelector(button.dataset.copyJson);
    if (!target) return;
    try {
      await navigator.clipboard.writeText(target.textContent);
      const original = button.textContent;
      button.textContent = "Copied";
      setTimeout(() => { button.textContent = original; }, 1500);
    } catch (error) {
      button.textContent = "Copy failed";
    }
  });
});
document.querySelectorAll("table[data-sortable]").forEach(makeTableSortable);

const exportForm = document.querySelector("#conversation-export-form");
if (exportForm) {
  const checkboxes = Array.from(exportForm.querySelectorAll('input[name="conversation_ids"]'));
  const selectAll = exportForm.querySelector("#select-all-conversations");
  const exportButton = exportForm.querySelector("#export-json-button");
  const selectionCount = exportForm.querySelector("#export-selection-count");
  const preview = document.querySelector("#conversation-export-preview");
  const previewJsonSource = document.querySelector("#conversation-export-json-source");
  const previewJson = document.querySelector("#conversation-export-json");
  const download = exportForm.querySelector("#download-export-json");

  function updateSelection() {
    const selected = checkboxes.filter((checkbox) => checkbox.checked);
    exportButton.disabled = selected.length === 0;
    selectionCount.textContent = `${selected.length} selected`;
    if (selectAll) selectAll.checked = selected.length === checkboxes.length && checkboxes.length > 0;
  }

  checkboxes.forEach((checkbox) => checkbox.addEventListener("change", updateSelection));
  selectAll?.addEventListener("change", () => {
    checkboxes.forEach((checkbox) => { checkbox.checked = selectAll.checked; });
    updateSelection();
  });
  updateSelection();

  exportForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const params = new URLSearchParams();
    checkboxes.filter((checkbox) => checkbox.checked).forEach((checkbox) => {
      params.append("conversation_ids", checkbox.value);
    });
    exportButton.disabled = true;
    selectionCount.textContent = "Building preview...";
    download.hidden = true;
    try {
      const response = await fetch(`/conversations/export-preview?${params.toString()}`);
      const result = await response.json();
      if (!response.ok) {
        const validRows = Array.isArray(result.rows) ? result.rows : [];
        previewJsonSource.textContent = JSON.stringify(validRows, null, 2);
        throw new Error(result.detail || "Could not build the evaluation dataset.");
      }
      previewJsonSource.textContent = JSON.stringify(result, null, 2);
      preview.hidden = false;
      previewJson.codeEditor?.dispose();
      previewJson.codeEditor = null;
      mountCodeView(previewJson);
      download.href = `/conversations/export.jsonl?${params.toString()}`;
      download.hidden = false;
    } catch (error) {
      previewJsonSource.textContent = `Error: ${error.message}`;
      preview.hidden = false;
      previewJson.codeEditor?.dispose();
      previewJson.codeEditor = null;
      if (typeof monaco !== "undefined") mountCodeView(previewJson);
    } finally {
      updateSelection();
    }
  });
}
document.querySelectorAll("[data-note-panel]").forEach((panel) => {
  const textarea = panel.querySelector("[data-note-text]");
  const count = panel.querySelector("[data-note-count]");
  const status = panel.querySelector("[data-note-status]");
  const save = panel.querySelector("[data-note-save]");
  let original = textarea.value;

  function updateNoteState() {
    count.textContent = `${textarea.value.length.toLocaleString()} / 10,000`;
    if (textarea.value !== original) {
      status.textContent = "Unsaved changes";
      status.className = "unsaved";
    }
  }

  updateNoteState();
  textarea.addEventListener("input", updateNoteState);
  save.addEventListener("click", async () => {
    save.disabled = true;
    status.textContent = "Saving...";
    status.className = "";
    try {
      const response = await fetch(`/conversations/${encodeURIComponent(panel.dataset.conversationId)}/notes`, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({notes: textarea.value}),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Could not save notes.");
      textarea.value = result.notes;
      original = textarea.value;
      status.textContent = `Last saved ${result.updated_at}`;
      count.textContent = `${textarea.value.length.toLocaleString()} / 10,000`;
    } catch (error) {
      status.textContent = error.message;
      status.className = "error";
    } finally {
      save.disabled = false;
    }
  });
});

document.querySelectorAll("[data-save-golden]").forEach((button) => {
  button.addEventListener("click", async () => {
    const source = document.querySelector("#dataset-golden-source");
    const status = document.querySelector("#dataset-golden-status");
    const reset = document.querySelector("[data-reset-golden]");
    button.disabled = true;
    status.className = "";
    status.textContent = "Saving...";
    try {
      const response = await fetch(`/conversations/${encodeURIComponent(button.dataset.conversationId)}/dataset-override`, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({payload: source?.textContent || ""}),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Could not save the Edited JSON.");
      status.textContent = `Edited override saved ${result.updated_at}`;
      goldenEditorBaseline = source?.textContent || "";
      button.disabled = true;
      if (reset) reset.disabled = false;
      const headingBadge = document.querySelector("h2 .edited-badge");
      if (!headingBadge) {
        const heading = Array.from(document.querySelectorAll("h2")).find((item) => item.textContent.includes("Edited JSON"));
        if (heading) {
          const badge = document.createElement("span");
          badge.className = "edited-badge";
          badge.textContent = "Edited";
          heading.append(" ", badge);
        }
      }
    } catch (error) {
      status.textContent = `Not saved: ${error.message}`;
      status.className = "error";
    } finally {
      button.disabled = false;
    }
  });
});

document.querySelectorAll("[data-reset-golden]").forEach((button) => {
  button.addEventListener("click", async () => {
    if (!window.confirm("Reset this conversation to the original App Insights payload?")) return;
    const status = document.querySelector("#dataset-golden-status");
    const goldenSource = document.querySelector("#dataset-golden-source");
    const originalSource = document.querySelector("#dataset-original-source");
    button.disabled = true;
    try {
      const response = await fetch(`/conversations/${encodeURIComponent(button.dataset.conversationId)}/dataset-override`, {method: "DELETE"});
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Could not reset the Edited JSON.");
      if (goldenSource && originalSource) {
        goldenSource.textContent = originalSource.textContent;
        const editor = document.querySelector("#dataset-golden-json")?.codeEditor;
        editor?.setValue(originalSource.textContent);
        goldenEditorBaseline = originalSource.textContent;
      }
      status.textContent = "Generated from App Insights";
      status.className = "";
      button.disabled = true;
      document.querySelectorAll(".edited-badge").forEach((badge) => badge.remove());
      button.disabled = true;
      updateGoldenDirtyState();
    } catch (error) {
      status.textContent = error.message;
      status.className = "error";
      button.disabled = false;
    }
  });
});

document.querySelectorAll("[data-trace-toggle]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".trace-view details").forEach((detail) => {
      detail.open = button.dataset.traceToggle === "open";
    });
  });
});
