import {
  $, button, compact, el, inspector, options, paragraph, request, setBusy,
} from "./controls.js";
import {
  batchView, comparisonView, deltaView, historyView, inventoryView,
  openingBatchList, openingCard, openingView, packetView, queueView,
  receiptView, reviewView, shelfView,
} from "./views.js";

const views = [
  ["opening", "Opening confirmation"],
  ["review", "Entry review"],
  ["compare", "Policy comparison"],
  ["queue", "Recording round"],
  ["inventory", "Build inventory"],
  ["shelf", "Shelf handover"],
  ["history", "Reader shelf"],
];

const desk = {
  catalog: null,
  entry: null,
  profile: null,
  compare: null,
  view: "review",
  generation: 0,
  busy: false,
};

function notice(message = "", error = false) {
  const element = $("#notice");
  element.textContent = message;
  element.dataset.error = String(error);
}

function updateNav() {
  $("#tabs").replaceChildren();
  for (const [key, title] of views) {
    const control = button(title, () => chooseView(key));
    if (desk.view === key) control.setAttribute("aria-current", "page");
    $("#tabs").append(control);
  }
}

function availableCompare() {
  return desk.catalog.profiles.find(profile => profile.id !== desk.profile)?.id;
}

function updateSelections() {
  options($("#entry"), desk.catalog.entries, desk.entry);
  options($("#profile"), desk.catalog.profiles, desk.profile);
  desk.entry = $("#entry").value;
  desk.profile = $("#profile").value;
  if (!desk.compare || desk.compare === desk.profile) {
    desk.compare = availableCompare();
  }
  $("#build-name").textContent =
    desk.catalog.name + " · " + desk.catalog.version;
  updateNav();
}

function chooseView(key) {
  desk.view = key;
  updateNav();
  loadView();
}

function selectEntry(entry) {
  desk.entry = entry;
  $("#entry").value = entry;
  chooseView("review");
}

function selectProfile(profile) {
  desk.profile = profile;
  $("#profile").value = profile;
  desk.compare = availableCompare();
  chooseView("review");
}

const openingModel = {
  entries: [],
  profiles: [],
  selections: {},
  cards: {},
  batches: [],
  busy: false,
  confirmationId: null,
};

function openingOperations() {
  return {
    changeProfile(entry, profile) {
      openingModel.selections[entry] = profile;
      void loadOpeningCard(entry);
    },
    confirm: () => { void confirmOpening(); },
    inspectReceipt: openReceipt,
    inspectPacket: openPacket,
    openBatch: (id) => openBatch(id),
    openReview(entry, profile) {
      desk.entry = entry;
      $("#entry").value = entry;
      if (profile && desk.catalog.profiles.some(item => item.id === profile)) {
        desk.profile = profile;
        $("#profile").value = profile;
        desk.compare = availableCompare();
      }
      chooseView("review");
    },
  };
}

function paintOpeningCard(entry) {
  const root = document.querySelector(`[data-opening-card-root="${entry}"]`);
  if (!root) return;
  const fallbackTitle = openingModel.entries.find(item => item.id === entry)?.title ?? entry;
  const card = openingModel.cards[entry] ?? {entry, title: fallbackTitle, loading: true};
  root.replaceWith(openingCard(
    card, openingModel.profiles, openingModel.selections[entry], openingOperations()));
}

async function loadOpeningCard(entry) {
  const profile = openingModel.selections[entry];
  const title = openingModel.entries.find(item => item.id === entry)?.title ?? entry;
  openingModel.cards[entry] = {entry, title, loading: true};
  paintOpeningCard(entry);
  try {
    const report = await request(path("review", entry, profile));
    openingModel.cards[entry] = {entry, title: report.entryTitle, loading: false, report};
  } catch (error) {
    openingModel.cards[entry] = {entry, title, loading: false, report: null, error: error.message};
  }
  paintOpeningCard(entry);
  syncOpeningBar();
}

async function refreshOpeningCards() {
  await Promise.all(openingModel.entries.map(entry => loadOpeningCard(entry.id)));
  syncOpeningBar();
}

function syncOpeningBar() {
  const buttonNode = document.getElementById("opening-confirm");
  if (buttonNode) {
    const allReady = openingModel.entries.every(
      entry => openingModel.cards[entry.id]?.report?.gate?.ready);
    buttonNode.disabled = openingModel.busy || !allReady;
    buttonNode.textContent = openingModel.busy
      ? "Confirming…" : "Confirm both entries & open shelves";
  }
  const hint = document.getElementById("opening-hint");
  if (hint && openingModel.confirmationId) {
    hint.textContent = "Retrying the same confirmation token (" +
      compact(openingModel.confirmationId, 18) +
      "): the original batch result is returned and no second activation happens.";
  }
}

async function refreshOpeningBatches() {
  const host = document.querySelector("[data-opening-batches]");
  if (!host) return;
  try {
    const result = await request("batches");
    openingModel.batches = result.batches ?? [];
    host.replaceChildren(openingBatchList(openingModel.batches, openingOperations()));
  } catch (error) {
    host.replaceChildren(el("p", error.message));
  }
}

function mintConfirmationId() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
  return "cfm-" + Date.now().toString(16) + Math.random().toString(16).slice(2);
}

async function confirmOpening() {
  if (openingModel.busy) return;
  const items = [];
  for (const entry of openingModel.entries) {
    const profile = openingModel.selections[entry.id];
    const report = openingModel.cards[entry.id]?.report;
    if (!report) {
      notice("Wait for both entry reviews to finish loading.", true);
      return;
    }
    if (!report.gate.ready) {
      notice(entry.title + " is not ready under " + report.profileTitle +
        "; the whole batch keeps the current service.", true);
      return;
    }
    items.push({entry: entry.id, profile, plan: report.plan,
      receipt: report.gate.receipt});
  }
  if (!openingModel.confirmationId) openingModel.confirmationId = mintConfirmationId();
  openingModel.busy = true;
  syncOpeningBar();
  setBusy(true);
  try {
    const result = await request("batch/confirm", {
      confirmation: openingModel.confirmationId,
      items,
    });
    openingModel.confirmationId = null;
    notice("Joint opening " + result.batch + " switched " + result.count +
      " reader addresses together (" + result.items.map(item => item.entry).join(", ") + ").");
    await refreshOpeningCards();
    await refreshOpeningBatches();
  } catch (error) {
    notice(error.message, true);
    if (/plan changed|witness changed|different request/i.test(error.message)) {
      openingModel.confirmationId = null;
    }
    await refreshOpeningCards();
  } finally {
    openingModel.busy = false;
    setBusy(false);
    syncOpeningBar();
  }
}

function mountOpening() {
  openingModel.entries = desk.catalog.entries;
  openingModel.profiles = desk.catalog.profiles;
  for (const entry of openingModel.entries) {
    if (!openingModel.selections[entry.id]) {
      openingModel.selections[entry.id] = desk.profile || desk.catalog.profiles[0].id;
    }
    if (!openingModel.cards[entry.id]) {
      openingModel.cards[entry.id] = {entry: entry.id, title: entry.title, loading: true};
    }
  }
  const element = openingView(openingModel, openingOperations());
  void refreshOpeningCards();
  void refreshOpeningBatches();
  return element;
}

function path(...parts) {
  return parts.map(encodeURIComponent).join("/");
}

async function loadView() {
  const generation = ++desk.generation;
  setBusy(true);
  notice();
  const {view, entry, profile, compare} = desk;
  try {
    let element;
    switch (view) {
      case "opening": {
        element = mountOpening();
        break;
      }
      case "review": {
        const report = await request(path("review", entry, profile));
        element = reviewView(report, {
          record: () => startVisit(entry, profile),
          publish: () => publish(entry, profile, report.plan),
          receipt: openReceipt,
          cancel: cancelVisit,
        });
        break;
      }
      case "compare": {
        if (!compare) {
          element = document.createElement("p");
          element.textContent = "Declare a second policy to compare selections.";
          break;
        }
        const difference = await request(path("compare", entry, profile, compare));
        element = comparisonView(difference, desk.catalog.profiles, {
          chooseCompare: id => {
            desk.compare = id;
            loadView();
          },
          openReview: selectProfile,
        });
        break;
      }
      case "queue": {
        const queue = await request(path("queue", profile));
        element = queueView(queue, {
          next: () => nextVisit(profile),
          openReview: selectEntry,
        });
        break;
      }
      case "inventory": {
        const inventory = await request("inventory");
        element = inventoryView(inventory);
        break;
      }
      case "shelf": {
        const report = await request("shelf");
        element = shelfView(report, {
          packet: openPacket,
          opening: () => chooseView("opening"),
          review: (entry, profile) => {
            desk.entry = entry;
            $("#entry").value = entry;
            if (profile && desk.catalog.profiles.some(p => p.id === profile)) {
              desk.profile = profile;
              $("#profile").value = profile;
              desk.compare = availableCompare();
            }
            chooseView("review");
          },
        });
        break;
      }
      case "history": {
        const history = await request(path("history", entry));
        element = historyView(history, {
          packet: openPacket,
          delta: id => openDelta(entry, profile, id),
          restore: id => restore(entry, id),
        });
        break;
      }
    }
    if (generation !== desk.generation) return;
    $("#panel").replaceChildren(element);
  } catch (error) {
    if (generation === desk.generation) notice(error.message, true);
  } finally {
    if (generation === desk.generation) setBusy(false);
  }
}

async function mutate(operation, success) {
  if (desk.busy) return;
  desk.busy = true;
  setBusy(true);
  try {
    const result = await operation();
    await loadView();
    notice(success(result));
    return result;
  } catch (error) {
    notice(error.message, true);
  } finally {
    desk.busy = false;
    setBusy(false);
  }
}

function openVisitTab(url, windowHandle) {
  if (windowHandle) {
    windowHandle.opener = null;
    windowHandle.location.href = url;
  }
}

async function startVisit(entry, profile) {
  if (desk.busy) return;
  const tab = window.open("about:blank", "_blank");
  const result = await mutate(
    () => request(path("record", entry, profile), {}),
    session => "Visit created. " + (tab ? "Use the new tab." : session.url));
  if (result) openVisitTab(result.url, tab);
  else if (tab) tab.close();
}

async function nextVisit(profile) {
  if (desk.busy) return;
  const tab = window.open("about:blank", "_blank");
  const result = await mutate(
    () => request(path("next", profile), {}),
    assignment => assignment.assigned ?
      "Assigned " + assignment.entry + "." : assignment.reason);
  if (result?.assigned) openVisitTab(result.session.url, tab);
  else if (tab) tab.close();
}

async function cancelVisit(id) {
  await mutate(() => request(path("cancel", id), {}), () => "Visit cancelled.");
}

async function publish(entry, profile, plan) {
  await mutate(
    () => request(path("publish", entry, profile), {plan}),
    result => result.changed ?
      "Reader delivery activated." : "This delivery is already active.");
}

async function restore(entry, id) {
  await mutate(() => request(path("restore", entry, id), {}),
    result => result.changed ? "Historical delivery restored." : "Already active.");
}

async function showInspection(route, title, builder) {
  try {
    const result = await request(route);
    inspector(title, builder(result));
  } catch (error) {
    notice(error.message, true);
  }
}

function openReceipt(id) {
  return showInspection(path("receipt", id), "Filed recording", receiptView);
}

function openPacket(id) {
  return showInspection(path("packet", id), "Sealed reader delivery",
    report => packetView(report, {batch: openBatch}));
}

function openBatch(id) {
  return showInspection(path("batch", id), "Joint opening batch",
    report => batchView(report, {receipt: openReceipt, packet: openPacket}));
}

function openDelta(entry, profile, id) {
  return showInspection(path("delta", entry, profile, id),
    "Compare to current review", deltaView);
}

$("#close").addEventListener("click", () => $("#inspector").close());
$("#entry").addEventListener("change", () => {
  desk.entry = $("#entry").value;
  loadView();
});
$("#profile").addEventListener("change", () => {
  desk.profile = $("#profile").value;
  desk.compare = availableCompare();
  loadView();
});
$("#refresh").addEventListener("click", loadView);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && desk.catalog && !desk.busy) loadView();
});

async function initialize() {
  try {
    desk.catalog = await request("catalog");
    updateSelections();
    await loadView();
  } catch (error) {
    notice(error.message, true);
  }
}
initialize();
