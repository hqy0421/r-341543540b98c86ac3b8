import {
  actions, append, button, bytes, callout, column, compact, el, filterTable,
  inspector, link, list, metricCards, milliseconds, number, numeric, pairs,
  paragraph, section, selectField, statusTag, table, tag, timelineBar, timestamp,
} from "./controls.js";
const stageLabel = stage => stage === "opening" ? "Opening" : "Reading room";

function declarationReason(row) {
  const parts = [row.policy.reason];
  for (const cause of row.causes) {
    if (cause.asset !== row.id) parts.push(cause.asset + ": " + cause.reason);
  }
  return parts.join(" / ");
}

function resourceDetail(row) {
  return append(el("div"),
    section("Directory record", pairs([
      ["Identifier", row.id],
      ["File", row.file ?? "Fileless reservation"],
      ["Resource kind", row.kind],
      ["Group", row.group],
      ["Content size", bytes(row.size)],
      ["SHA-256", row.sha256 ?? "—"],
      ["Declared dependencies", list(row.depends)],
    ])),
    section("Entry requirement", pairs([
      ["Stage", stageLabel(row.use.stage)],
      ["Priority", tag(row.use.level)],
      ["Roots", list(row.use.roots)],
      ["Parents", list(row.use.parents)],
      ["Required through", list(row.use.requiredBy)],
      ["Opening through", list(row.use.openingBy)],
    ])),
    section("Applied policy", pairs([
      ["Rule", row.policy.rule ?? "Profile default"],
      ["Action", row.policy.action],
      ["Resolution", declarationReason(row)],
      ["Blockers", list(row.policy.blockedBy)],
      ["Availability", row.served ? "Included" : "Omitted"],
      ["Recording", row.needsProof ? "Required" : "Optional"],
    ])));
}

function resourceTable(rows) {
  return table([
    {label: "Resource", value: row => button(row.title, () =>
      inspector(row.title, resourceDetail(row)))},
    column("Kind", "kind"),
    column("Group", "group"),
    {label: "Use", value: row => stageLabel(row.use.stage) + " · " + row.use.level},
    {label: "Selection", value: row => tag(row.served ? "Included" : "Omitted",
      row.served ? "ready" : "hold")},
    {label: "Evidence", value: row => row.needsProof ? "Required" : "—"},
    {label: "Reason", value: declarationReason},
  ], rows);
}

function rootReview(roots) {
  return table([
    column("Declared root", "root"),
    column("Priority", "level"),
    column("Stage", "stage", stageLabel),
    column("Complete set", "members", list),
    column("Unavailable", "missing", list),
    {label: "Resolution", value: row => row.complete ? tag("Complete", "ready") : tag("Omitted", "hold")},
  ], roots);
}

function ruleReview(rules) {
  return table([
    column("Declaration", "id"),
    column("Kind", "kind"),
    column("Group", "group"),
    column("Action", "action", tag),
    column("Matching", "matched", list),
    numeric("Available", "available"),
    numeric("Omitted", "omitted"),
    column("Reason", "reason"),
  ], rules);
}

function headerReview(report) {
  const rows = Object.keys(report.readerDirectives).map(key => ({
    name: key,
    reader: report.readerDirectives[key],
    preview: report.previewDirectives[key],
  }));
  return table([
    column("Directive", "name"),
    column("Reader delivery", "reader"),
    column("Recording visit", "preview"),
  ], rows);
}

function recordingHistory(report, operations) {
  const byId = new Map(report.recordings.map(row => [row.id, row]));
  const pending = report.sessions.filter(row => !byId.has(row.id)).map(row => ({
    id: row.id,
    state: row.state,
    browser: "—",
    closed: null,
    missing: [],
    metrics: null,
    url: row.url,
  }));
  const filed = report.recordings.map(row => ({...row, state: "finished"}));
  return table([
    {label: "Visit", value: row => compact(row.id)},
    {label: "State", value: row => statusTag(row.state)},
    column("Filed at", "closed", timestamp),
    {label: "Files observed", value: row => row.metrics?.unique ?? "—"},
    {label: "Coverage", value: row => row.state === "finished" ?
      (row.complete ? tag("Complete", "ready") : list(row.missing)) : "—"},
    {label: "Action", value: row => {
      switch (row.state) {
        case "finished":
          return button("Inspect proof", () => operations.receipt(row.id));
        case "open":
          return actions(link("Continue visit", row.url),
            button("Cancel visit", () => operations.cancel(row.id)));
        default:
          return "—";
      }
    }},
  ], [...pending, ...filed]);
}

function guidance(report) {
  const order = report.order;
  const block = append(el("div"), paragraph(order.reason));
  if (order.roots.length) {
    block.append(pairs([["Affected roots", list(order.roots)]]));
  }
  if (order.steps.length) {
    const steps = el("ol");
    for (const step of order.steps) {
      steps.append(append(el("li"), el("strong", step.label),
        paragraph(list(step.members))));
    }
    block.append(steps);
  }
  return block;
}

export function reviewView(report, operations) {
  const top = append(el("div"),
    actions(statusTag(report.gate.status),
      button("Start recording visit", operations.record),
      button("Publish to reader", operations.publish, !report.gate.ready),
      report.active ? link("Open current reader", "/reader/" + report.entry + "/") : null),
    metricCards([
      {label: "Declared resources", value: report.resources.length},
      {label: "Selected resources", value: report.members.length},
      {label: "Proof required", value: report.proof.length},
      {label: "Complete proof missing", value: report.gate.missing.length},
    ]),
    pairs([
      ["Plan", compact(report.plan, 20)],
      ["Build", compact(report.build, 20)],
      ["Policy", report.profileTitle],
      ["Selected proof", compact(report.gate.receipt)],
    ]));
  if (report.gate.blockers.length) {
    top.append(callout("Required roots unavailable: " + list(report.gate.blockers), "hold"));
  }
  if (report.gate.missing.length) {
    top.append(callout("Missing proof: " + list(report.gate.missing), "hold"));
  }
  return append(el("div"),
    section(report.entryTitle, top),
    section("Next action", guidance(report)),
    section("Resource review", filterTable("Search",
      report.resources, row => [row.id, row.title, row.kind, row.group, row.policy.reason].join(" "), resourceTable)),
    section("Declared entry roots", rootReview(report.roots)),
    section("Recording visits", recordingHistory(report, operations)),
    section("Policy declarations", ruleReview(report.rules)),
    section("Response policies", headerReview(report)));
}

function overviewDifference(diff) {
  const before = new Set(diff.left.members);
  const after = new Set(diff.right.members);
  const added = [...after].filter(name => !before.has(name));
  const removed = [...before].filter(name => !after.has(name));
  const witnessBefore = new Set(diff.left.proof);
  return pairs([
    ["Added resources", list(added)],
    ["Removed resources", list(removed)],
    ["New evidence", list(diff.right.proof.filter(name => !witnessBefore.has(name)))],
    ["Required roots held", list(diff.right.blockers)],
  ]);
}

export function comparisonView(diff, profiles, operations) {
  const controls = selectField("Compare with", profiles.filter(p => p.id !== diff.left.profile),
    diff.right.profile, operations.chooseCompare);
  const summary = table([
    column("Policy", "profileTitle"),
    {label: "Members", value: row => row.members.length},
    {label: "Proof", value: row => row.proof.length},
    column("Required roots held", "blockers", list),
    column("Plan", "plan", compact),
  ], [diff.left, diff.right]);
  const changed = table([
    column("Resource", "title"),
    {label: diff.left.profileTitle, value: row => row.before.action + " · " + row.before.reason},
    {label: diff.right.profileTitle, value: row => row.after.action + " · " + row.after.reason},
    {label: "Membership", value: row => row.wasServed === row.nowServed ?
      "Unchanged" : row.nowServed ? tag("Added", "ready") : tag("Removed", "hold")},
    {label: "Evidence", value: row => row.wasWitnessed === row.needsWitness ?
      "Unchanged" : row.needsWitness ? "New requirement" : "No longer required"},
  ], diff.changes, "These policies select the same declared resources and evidence.");
  return append(el("div"),
    section("Policy comparison", controls, summary, overviewDifference(diff)),
    section("Changed declarations and decisions", changed),
    actions(button("Review selected comparison policy", () => operations.openReview(diff.right.profile))));
}

export function queueView(queue, operations) {
  const head = metricCards([
    {label: "Ready", value: queue.counts.ready},
    {label: "Awaiting recording", value: queue.counts["awaiting-recording"]},
    {label: "Policy hold", value: queue.counts["policy-hold"]},
  ]);
  const rows = table([
    {label: "Entry", value: row => button(row.entryTitle, () => operations.openReview(row.entry))},
    column("Status", "status", statusTag),
    column("Missing proof", "missing", list),
    column("Held roots", "blockers", list),
    {label: "Open visits", value: row => row.openSessions.length},
    {label: "Reader status", value: row => row.isCurrent ?
      tag("Current", "ready") : row.active ? tag("Previous packet") : "Unpublished"},
    {label: "Assignment", value: row => row.order.action},
  ], queue.entries);
  const available = queue.entries.some(row => row.status === "awaiting-recording" &&
    !row.openSessions.length);
  return append(el("div"), section("Recording round", head,
    actions(button("Claim next visit", operations.next, !available))),
    section("Entry assignments", rows));
}

function inventoryDetail(row) {
  return append(el("div"),
    section("Catalog record", pairs([
      ["Id", row.id],
      ["Kind", row.kind],
      ["Group", row.group],
      ["File", row.file ?? "Fileless reservation"],
      ["SHA-256", row.sha256],
      ["Size", bytes(row.size)],
      ["Dependencies", list(row.depends)],
    ])),
    section("Policy-specific uses", table([
      column("Entry", "entry"),
      column("Profile", "profile"),
      column("Level", "level"),
      column("Stage", "stage", stageLabel),
      column("Roots", "roots", list),
      column("Decision", "action"),
      {label: "Served", value: use => use.served ? tag("Included", "ready") : tag("Omitted")},
    ], row.uses, "This resource is not declared in any entry.")));
}

export function inventoryView(inventory) {
  const totals = table([
    column("Entry", "entry"),
    column("Profile", "profile"),
    numeric("Selected", "served"),
    numeric("Proof required", "proof"),
  ], inventory.totals);
  const draw = records => table([
    {label: "Asset", value: row => button(row.title, () => inspector(row.title, inventoryDetail(row)))},
    column("Group", "group"),
    column("Kind", "kind"),
    {label: "Size", value: row => bytes(row.size)},
    numeric("Entries", "entryCount"),
    {label: "Policy selections", value: row => row.uses.filter(use => use.served).length},
  ], records);
  return append(el("div"),
    section("Build inventory", filterTable("Resource databases", inventory.assets,
      row => [row.title, row.id, row.group, row.kind, row.file].join(" "), draw)),
    section("Selection totals per profile", totals),
    section("Rules with unmatched entries", table([
      column("Profile", "profile"),
      column("Rule", "rule"),
      column("Unmatched entries", "entries", list),
    ], inventory.unmatched)));
}

export function historyView(history, operations) {
  const deliveries = table([
    {label: "Packet", value: row => button(compact(row.id, 16),
      () => operations.packet(row.id))},
    column("Profile", "profile"),
    column("Version", "version"),
    column("Created", "created", timestamp),
    numeric("Resources", "resources"),
    numeric("Size", "size", bytes),
    {label: "Reader", value: row => row.active ?
      link("Active delivery", "/reader/" + row.entry + "/") :
      button("Restore packet", () => operations.restore(row.id))},
    {label: "Compare", value: row => button("Compare to review", () => operations.delta(row.id))},
  ], history.packages, "No sealed delivery yet. Publish from a ready review.");
  const movement = table([
    numeric("No.", "seq"),
    column("Operation", "operation"),
    column("Prior packet", "prior", compact),
    column("New packet", "packet", compact),
    column("Activated", "at", timestamp),
  ], history.movements);
  return append(el("div"),
    section("Sealed reader deliveries", deliveries),
    section("Activation history", movement));
}

const shelfStates = {
  "unpublished": "Unpublished",
  "aligned": "Aligned with review",
  "historical": "Earlier plan",
  "historical-hold": "Current plan held",
  "retired-entry": "Retired entry",
  "retired-policy": "Retired policy",
  "damaged": "Integrity problem",
};

function changesDetail(row) {
  return section("Resource differences", table([
    column("Asset", "asset"),
    column("Change", "status", tag),
    column("Fields", "fields", list),
  ], row.changes, "No resource difference declared."));
}

function handoverControl(row, operations) {
  const nodes = [];
  if (!["retired-entry", "damaged"].includes(row.status)) {
    nodes.push(button("Review entry", () => operations.review(row.entry, row.profile)));
  }
  if (row.packet && row.status !== "damaged") {
    nodes.push(button("Inspect reader copy", () => operations.packet(row.packet)));
  }
  if (row.changes.length) {
    nodes.push(button("See resource differences", () =>
      inspector(row.title, changesDetail(row))));
  }
  return actions(nodes);
}

function shelfRows(rows, operations) {
  return table([
    column("Reader entry", "title"),
    {label: "Review status", value: row => tag(shelfStates[row.status], row.status === "aligned" ?
      "ready" : row.status === "damaged" || row.status === "historical-hold" ? "hold" : "")},
    column("Active version", "packetVersion"),
    column("Declared policy", "profile"),
    column("Reason", "reason"),
    {label: "Action", value: row => handoverControl(row, operations)},
  ], rows);
}

export function shelfView(report, operations) {
  const storage = report.storage;
  const stats = metricCards([
    {label: "Active reader entries", value: storage.activeEntries},
    {label: "Sealed deliveries", value: storage.deliveries},
    {label: "Filed recordings", value: storage.recordings},
    {label: "Unique resource blobs", value: storage.uniqueFiles},
    {label: "Stored content", value: bytes(storage.storedBytes)},
  ]);
  const counts = Object.entries(report.counts).map(([status, count]) => ({
    label: shelfStates[status],
    value: count,
  }));
  const controls = ["All states", ...Object.keys(report.counts)].map(status => ({
    id: status,
    title: shelfStates[status] ?? status,
  }));
  const target = el("div");
  function choose(state) {
    const visible = state === "All states" ? report.entries :
      report.entries.filter(row => row.status === state);
    target.replaceChildren(shelfRows(visible, operations));
  }
  choose("All states");
  const filter = selectField("Reader status", controls, "All states", choose);
  const openingAction = operations.opening
    ? actions(button("Confirm both entries in one opening", operations.opening))
    : null;
  return append(el("div"),
    section("Reader shelf handover", stats, metricCards(counts), openingAction),
    section("Current reader slots", filter, target));
}

export function openingCard(card, profiles, selectedProfile, operations) {
  const root = el("div", null, {className: "opening-card",
    data: {openingCardRoot: card.entry}});
  const stateTag = card.loading
    ? tag("Loading", "")
    : card.error ? tag("Review error", "hold")
    : statusTag(card.report.gate.status);
  const heading = append(el("h3"), el("span", card.title), stateTag);
  const profileSelect = selectField("Each entry's selected archive / policy",
    profiles, selectedProfile, value => operations.changeProfile(card.entry, value));
  const body = el("div", null, {className: "opening-card-body"});
  if (card.loading) {
    body.append(paragraph("Checking the current plan, filed witnesses and gate…"));
  } else if (card.error) {
    body.append(callout(card.error, "hold"));
  } else {
    const report = card.report;
    const witness = report.gate.receipt
      ? button(compact(report.gate.receipt, 16),
          () => operations.inspectReceipt(report.gate.receipt))
      : "—";
    const reader = report.active
      ? link("Open current reader", "/reader/" + card.entry + "/")
      : tag("Unpublished");
    body.append(pairs([
      ["Plan", compact(report.plan, 20)],
      ["Selected witness", witness],
      ["Current reader", reader],
    ]));
    if (report.gate.blockers.length) {
      body.append(callout("Required roots unavailable: " + list(report.gate.blockers), "hold"));
    }
    if (report.gate.missing.length) {
      body.append(callout("Missing witness: " + list(report.gate.missing), "hold"));
    }
    if (report.gate.ready) {
      body.append(callout("Ready — this entry's own archive and adopted witness are complete.", "ready"));
    }
    body.append(actions(
      button("Open entry review", () => operations.openReview(card.entry, report.profile)),
      report.gate.receipt
        ? button("Inspect adopted witness", () => operations.inspectReceipt(report.gate.receipt))
        : null,
    ));
  }
  return append(root, heading, profileSelect, body);
}

export function openingBatchList(batches, operations) {
  if (!batches.length) {
    return paragraph("No joint opening confirmed yet. Prepare both entries and use the single confirmation above.");
  }
  return table([
    {label: "Batch", value: row => button(compact(row.id, 18),
      () => operations.openBatch(row.id))},
    column("Confirmed at", "created", timestamp),
    {label: "Entries", value: row => list(row.entries)},
    {label: "Witnesses actually adopted", value: row => append(el("div"),
      ...row.items.map(item => el("div",
        item.entry + ": " + compact(item.receipt, 14) + (item.active ? " · active" : ""))))},
    {label: "Active slots", value: row => list(
      row.items.filter(item => item.active).map(item => item.entry))},
  ], batches);
}

export function openingView(model, operations) {
  const cards = model.entries.map(entry => openingCard(
    model.cards[entry.id] ?? {entry: entry.id, title: entry.title, loading: true},
    model.profiles, model.selections[entry.id], operations));
  const allReady = model.entries.every(
    entry => model.cards[entry.id]?.report?.gate?.ready);
  const confirmButton = button(
    model.busy ? "Confirming…" : "Confirm both entries & open shelves",
    operations.confirm, model.busy || !allReady);
  confirmButton.id = "opening-confirm";
  const hint = model.confirmationId
    ? "Retrying the same confirmation token (" + compact(model.confirmationId, 18) +
      "): the original batch result is returned and no second activation happens."
    : "One confirmation validates both entries against their own selected archives and switches both reader addresses atomically.";
  const hintNode = paragraph(hint);
  hintNode.id = "opening-hint";
  const batchesHost = el("div", null, {data: {openingBatches: "1"}});
  if (model.batches.length) {
    batchesHost.append(openingBatchList(model.batches, operations));
  } else {
    batchesHost.append(paragraph("Loading confirmed batches…"));
  }
  return append(el("div"),
    section("Joint opening confirmation",
      paragraph("The exhibition hall and the reading room are confirmed together from this same shelf desk. " +
        "Each entry must be ready under the policy selected for that entry. If any plan or witness changes " +
        "after its review and before the confirmation, the whole batch keeps the current service."),
      append(el("div", null, {className: "opening-grid"}), cards),
      append(actions(confirmButton), hintNode),
    ),
    section("Confirmed opening batches", batchesHost));
}

export function batchView(report, operations = {}) {
  const rows = table([
    column("Entry", "entryTitle"),
    column("Selected policy", "profileTitle"),
    column("Plan", "plan", compact),
    {label: "Witness actually adopted", value: item => item.receipt
      ? button(compact(item.receipt, 16), () => operations.receipt?.(item.receipt))
      : "—"},
    {label: "Sealed delivery", value: item => button(compact(item.packet, 16),
      () => operations.packet?.(item.packet))},
    {label: "Reader address", value: item => link("Open reader", "/reader/" + item.entry + "/")},
    {label: "Slot now", value: item => item.active ? tag("Active", "ready") : tag("Archived")},
  ], report.items);
  return append(el("div"),
    section("Batch identity", pairs([
      ["Batch", compact(report.id, 34)],
      ["Confirmation", compact(report.confirmation, 34)],
      ["Confirmed at", timestamp(report.created)],
      ["Entries", list(report.items.map(item => item.entry))],
    ])),
    section("Each sealed delivery and its traceable witness", rows),
    paragraph("Every row links the exact sealed packet and the filed recording that supplied its evidence; the same witness id is stored inside the sealed packet index."));
}

function receiptMetrics(report) {
  return metricCards([
    {label: "Requests", value: report.metrics.requests},
    {label: "Unique resources", value: report.metrics.unique},
    {label: "Recording span", value: milliseconds(report.metrics.span)},
    {label: "Transferred", value: bytes(report.metrics.transferred)},
  ]);
}

function timingTable(timeline) {
  const span = timeline.reduce((max, row) => Math.max(max, row.end), 0);
  return table([
    column("Asset", "asset"),
    column("Initiator", "initiator"),
    {label: "Interval", value: row => timelineBar(row.start, row.end, span)},
    numeric("Start", "start", milliseconds),
    numeric("Duration", "duration", milliseconds),
    numeric("Overlap", "overlap", milliseconds),
    numeric("Size", "decoded", bytes),
  ], timeline);
}

export function receiptView(report) {
  const overview = pairs([
    ["Filed", timestamp(report.closed)],
    ["Browser", report.browser],
    ["Entry", report.entry],
    ["Policy", report.profile],
    ["Plan", compact(report.plan, 32)],
    ["Incomplete at close", list(report.missingAtClose)],
  ]);
  const trace = table([
    column("Resource", "title"),
    column("Stage", "stage", stageLabel),
    column("State", "status", statusTag),
    numeric("Responses", "served"),
    numeric("Timing entries", "samples"),
    numeric("First", "first", milliseconds),
    numeric("Last", "last", milliseconds),
  ], report.resources, "Resource view available for the recording's current plan only.");
  const balance = table([
    column("Asset", "asset"),
    numeric("Responses", "responses"),
    numeric("Timing entries", "timings"),
    numeric("Without timing", "unmeasured"),
  ], report.balance);
  return append(el("div"), section("Recording", overview, receiptMetrics(report)),
    section("Coverage", trace),
    section("Response reconciliation", balance),
    section("Local browser resource timing", timingTable(report.timeline)));
}

export function packetView(report, operations = {}) {
  const batchRow = report.batch
    ? ["Opening batch", button(compact(report.batch.batch, 18),
        () => operations.batch?.(report.batch.batch))]
    : ["Opening batch", "—"];
  const summary = pairs([
    ["Entry", report.title],
    ["Profile", report.profile],
    ["Version", report.version],
    ["Plan", compact(report.plan, 32)],
    ["Build", compact(report.build, 32)],
    ["Proof", compact(report.receipt, 32)],
    batchRow,
    ["Shelf", report.active ? tag("Active", "ready") : tag("Archived")],
    ["Reader copy", link("Open sealed packet", "/sealed/" + report.id + "/")],
    ["Portable archive", el("a", "Download", {href: "/download/" + report.id})],
  ]);
  const groups = Object.entries(report.byKind).map(([kind, stats]) => ({kind, ...stats}));
  const groupTable = table([
    column("Kind", "kind"),
    numeric("Files", "files"),
    numeric("Opening", "opening"),
    numeric("Size", "bytes", bytes),
  ], groups);
  const contents = table([
    column("Resource", "title"),
    column("File", "file"),
    column("Kind", "kind"),
    column("Stage", "stage", stageLabel),
    numeric("Size", "size", bytes),
    column("SHA-256", "sha256", compact),
  ], report.members);
  return append(el("div"), section("Packet identity", summary),
    section("Reader response headers", pairs(Object.entries(report.headers))),
    section("Resource totals", groupTable),
    section("Sealed contents", contents));
}

export function deltaView(report) {
  return append(el("div"),
    section("Packet and current plan", pairs([
      ["Packet", compact(report.packet, 32)],
      ["Entry", report.entry],
      ["Profile", report.profile],
      ["Same plan", report.samePlan ? "Yes" : "No"],
      ["Previous proof", compact(report.previousProof)],
      ["Current evidence requirements", list(report.requiredNow)],
    ])),
    section("Resource changes", table([
      column("Asset", "asset"),
      column("Change", "status", tag),
      column("Fields changed", "fields", list),
    ], report.changes, "The served resource model is unchanged.")));
}
