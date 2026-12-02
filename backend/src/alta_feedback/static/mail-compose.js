// «Почта», new letter: redraws the preview frame while the text is typed.
// The server renders the letter (greeting, signature, links), so the preview is exactly what is sent.
(() => {
  const form = document.querySelector("form[data-live-preview]");
  const frame = document.querySelector("iframe[data-live-frame]");
  const state = document.querySelector("[data-live-state]");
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

  form.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(redraw, 350);
  });
})();
