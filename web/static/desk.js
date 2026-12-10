import {
  $, button, inspector, options, request, setBusy,
} from "./controls.js";
import {
  comparisonView, deltaView, historyView, inventoryView,
  packetView, queueView, receiptView, reviewView, shelfView,
} from "./views.js";

const views = [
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
  return showInspection(path("packet", id), "Sealed reader delivery", packetView);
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
