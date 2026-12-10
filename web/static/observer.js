(() => {
  "use strict";
  const session = document.querySelector('meta[name="session"]').content;
  const status = document.querySelector("#session-status");
  const detail = document.querySelector("#detail");
  const finish = document.querySelector("#finish");
  const content = document.querySelector("#detail-content");
  const loaded = new Set();
  const prefix = location.pathname + "assets/";
  let closing = false;
  let detailComplete = false;
  let failed = false;
  let submission;

  function announce(text, state) {
    status.textContent = text;
    status.dataset.state = state;
  }

  async function materialize(row) {
    if (loaded.has(row.dataset.id)) return;
    const link = row.querySelector("a[data-resource]");
    if (!link) return;
    const url = link.href;
    switch (row.dataset.kind) {
      case "data": {
        const response = await fetch(url);
        if (!response.ok) throw new Error("Cannot read " + link.textContent);
        const documentData = await response.json();
        const paragraph = document.createElement("p");
        paragraph.textContent = JSON.stringify(documentData, null, 2);
        content.append(paragraph);
        break;
      }
      case "image": {
        const photo = new Image();
        photo.alt = link.textContent;
        photo.src = url;
        await photo.decode();
        row.append(photo);
        break;
      }
      case "script":
      case "style": {
        const script = row.dataset.kind === "script";
        const node = document.createElement(script ? "script" : "link");
        if (script) node.src = url;
        else {
          node.rel = "stylesheet";
          node.href = url;
        }
        await new Promise((resolve, reject) => {
          node.onload = resolve;
          node.onerror = () => reject(new Error("Cannot load " + link.textContent));
          document.head.append(node);
        });
        break;
      }
    }
    loaded.add(row.dataset.id);
  }

  function samples() {
    return performance.getEntriesByType("resource").flatMap(entry => {
      const url = new URL(entry.name);
      if (url.origin !== location.origin || !url.pathname.startsWith(prefix)) return [];
      return [{
        path: url.pathname,
        initiator: entry.initiatorType,
        start: entry.startTime,
        end: entry.responseEnd,
        transferred: entry.transferSize,
        decoded: entry.decodedBodySize,
      }];
    });
  }

  async function loadStage(stage) {
    const rows = document.querySelectorAll('[data-resource]');
    for (const link of rows) {
      const row = link.closest("[data-kind]");
      if (row.dataset.stage === stage) await materialize(row);
    }
  }

  async function openDetail() {
    detail.disabled = true;
    finish.disabled = true;
    try {
      await loadStage("detail");
      detailComplete = true;
      announce("Detail card ready", "detail");
    } catch (error) {
      announce(error.message, "error");
    } finally {
      detail.disabled = detailComplete;
      finish.disabled = false;
    }
  }

  async function closeRecording() {
    if (closing) return;
    closing = true;
    finish.disabled = true;
    detail.disabled = true;
    try {
      submission ??= {
        browser: navigator.userAgent,
        timeOrigin: performance.timeOrigin,
        finishedAt: performance.now(),
        samples: samples(),
      };
      const response = await fetch("/api/finish/" + session, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(submission),
      });
      const receipt = await response.json();
      if (!response.ok) throw new Error(receipt.error);
      const message = receipt.complete ? "Ready for publication" :
        "Still required: " + receipt.missing.join(", ");
      announce(message, "filed");
    } catch (error) {
      announce(error.message, "error");
      finish.disabled = false;
      closing = false;
    }
  }

  for (const link of document.querySelectorAll("[data-resource]")) {
    link.addEventListener("click", event => {
      event.preventDefault();
      if (!detail.disabled && link.closest("[data-kind]").dataset.stage === "detail") {
        openDetail();
      }
    });
  }
  detail.disabled = true;
  finish.disabled = true;
  detail.addEventListener("click", openDetail);
  finish.addEventListener("click", closeRecording);
  window.addEventListener("load", async () => {
    try {
      await loadStage("opening");
      announce("Opening resources ready", "opening");
    } catch (error) {
      failed = true;
      announce(error.message, "error");
    }
    detail.disabled = failed;
    finish.disabled = false;
  });
})();
