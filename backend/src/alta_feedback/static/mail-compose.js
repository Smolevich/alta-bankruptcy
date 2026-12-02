// «Почта», new letter: redraws the preview frame while the text is typed, and collects attachments.
// The server renders the letter (greeting, signature, links), so the preview is exactly what is sent.
(() => {
  // A file picked twice (same name, size and date) is kept once.
  const fileKey = (file) => `${file.name}\u0000${file.size}\u0000${file.lastModified}`;

  /** Files already chosen plus a new pick: each new pick of the browser replaces its list, we add to ours. */
  const mergeFiles = (current, added) => {
    const seen = new Set(current.map(fileKey));
    const merged = [...current];
    for (const file of added) {
      if (seen.has(fileKey(file))) continue;
      seen.add(fileKey(file));
      merged.push(file);
    }
    return merged;
  };

  const withoutFile = (files, index) => files.filter((_, position) => position !== index);

  const megabytes = (bytes) => `${(bytes / (1024 * 1024)).toFixed(1).replace(".", ",")} МБ`;

  /** Warning shown under the list before sending; the server checks the same limits again. */
  const filesProblem = (files, maxCount, maxBytes) => {
    if (files.length > maxCount) return `Выбрано ${files.length} файлов, можно не больше ${maxCount}. Уберите лишние.`;
    const total = files.reduce((sum, file) => sum + file.size, 0);
    if (total > maxBytes) return `Вместе ${megabytes(total)}, можно не больше ${megabytes(maxBytes)}. Уберите лишние.`;
    return "";
  };

  if (typeof module === "object" && module.exports) {
    module.exports = { mergeFiles, withoutFile, filesProblem };
    return;
  }

  const form = document.querySelector("form[data-live-preview]");
  const frame = document.querySelector("iframe[data-live-frame]");
  const state = document.querySelector("[data-live-state]");

  function collectAttachments() {
    const input = document.querySelector("input[type=file][data-collect]");
    const list = document.querySelector("[data-file-list]");
    const note = document.querySelector("[data-file-note]");
    if (!input || !list || !note) return;
    try {
      new DataTransfer();
    } catch {
      // No DataTransfer constructor: the plain input still sends every file of one pick.
      return;
    }
    const maxCount = Number(input.dataset.maxFiles);
    const maxBytes = Number(input.dataset.maxBytes);
    // A browser may keep the last pick on «back»; start the list from it.
    let picked = Array.from(input.files);

    const render = () => {
      list.replaceChildren(
        ...picked.map((file, index) => {
          const item = document.createElement("li");
          const name = Object.assign(document.createElement("span"), { textContent: file.name });
          const size = Object.assign(document.createElement("span"), { className: "muted", textContent: megabytes(file.size) });
          const drop = Object.assign(document.createElement("button"), {
            type: "button", className: "ghost", textContent: "Убрать",
          });
          drop.setAttribute("aria-label", `Убрать ${file.name}`);
          drop.addEventListener("click", () => {
            picked = withoutFile(picked, index);
            sync();
          });
          item.append(name, size, drop);
          return item;
        }),
      );
      note.textContent = filesProblem(picked, maxCount, maxBytes);
    };

    const sync = () => {
      const transfer = new DataTransfer();
      picked.forEach((file) => transfer.items.add(file));
      input.files = transfer.files;
      render();
    };

    input.addEventListener("change", () => {
      picked = mergeFiles(picked, Array.from(input.files));
      sync();
    });
    render();
  }

  collectAttachments();
  if (!form || !frame) return;
  let timer = 0;
  let asked = 0;

  async function redraw() {
    const ticket = ++asked;
    const fields = new FormData(form);
    // Files go up only with «Предпросмотр», not on every keystroke.
    fields.delete("attachments");
    fields.delete("mode");
    const data = new URLSearchParams(fields);
    if (state) state.textContent = "Обновляется…";
    try {
      const response = await fetch(form.dataset.livePreview, {
        method: "POST", body: data, credentials: "same-origin",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
      });
      if (ticket !== asked) return;
      if (!response.ok) throw new Error(String(response.status));
      frame.srcdoc = await response.text();
      if (state) state.textContent = "Обновлено";
    } catch {
      if (ticket === asked && state) state.textContent = "Не обновилось — нажмите «Предпросмотр»";
    }
  }

  form.addEventListener("input", (event) => {
    if (event.target instanceof HTMLInputElement && event.target.type === "file") return;
    clearTimeout(timer);
    timer = setTimeout(redraw, 350);
  });
})();
