export const $ = selector => document.querySelector(selector);

export async function request(path, payload) {
  const options = payload === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  };
  const response = await fetch("/api/" + path, options);
  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.field ? result.field + ": " + result.error : result.error);
  }
  return result;
}

export function el(tag, text = null, options = {}) {
  const node = document.createElement(tag);
  if (text !== null && text !== undefined) node.textContent = String(text);
  for (const [key, value] of Object.entries(options)) {
    if (key === "className") {
      node.className = value;
    } else if (key === "data") {
      Object.assign(node.dataset, value);
    } else if (key === "disabled") {
      node.disabled = value;
    } else {
      node.setAttribute(key, value);
    }
  }
  return node;
}

export function append(parent, ...children) {
  for (const child of children.flat()) {
    if (child instanceof Node) parent.append(child);
    else if (child !== undefined && child !== null) parent.append(String(child));
  }
  return parent;
}

export function section(title, ...body) {
  const container = el("section", null, {className: "section"});
  return append(container, el("h2", title), ...body);
}

export function paragraph(text) {
  return el("p", text);
}

export function callout(text, tone) {
  return el("p", text, {className: "callout", data: {tone}});
}

export function button(label, callback, disabled = false) {
  const node = el("button", label, {type: "button", disabled});
  node.addEventListener("click", callback);
  return node;
}

export function link(label, path) {
  return el("a", label, {href: path, target: "_blank", rel: "noopener"});
}

export function actions(...nodes) {
  return append(el("div", null, {className: "actions"}), nodes);
}

export function options(select, records, selected) {
  select.replaceChildren();
  for (const record of records) {
    const option = el("option", record.title, {value: record.id});
    select.append(option);
  }
  if (records.some(record => record.id === selected)) select.value = selected;
}

export function selectField(title, records, current, change) {
  const field = el("label");
  const select = el("select");
  options(select, records, current);
  select.addEventListener("change", () => change(select.value));
  return append(field, title, select);
}

export function tag(text, tone = "") {
  return el("span", text, {className: "tag", data: {tone}});
}

const STATUS = {
  ready: "Ready for readers",
  "policy-hold": "Policy hold",
  "awaiting-recording": "Awaiting recording",
  publish: "Publish",
  record: "Record",
  "revise-declaration": "Review declarations",
  observed: "Observed",
  "response-only": "Response only",
  unobserved: "Not requested",
  missing: "Missing",
  open: "Open",
  cancelled: "Cancelled",
  finished: "Filed",
};

export function statusTag(status) {
  let tone = "";
  if (["ready", "observed", "publish", "finished"].includes(status)) tone = "ready";
  if (["policy-hold", "missing", "revise-declaration"].includes(status)) tone = "hold";
  return tag(STATUS[status] ?? status, tone);
}

export function compact(text, count = 12) {
  return text ? text.slice(0, count) : "—";
}

export function timestamp(text) {
  return text ? new Date(text).toLocaleString() : "—";
}

export function number(value) {
  return new Intl.NumberFormat(undefined, {maximumFractionDigits: 2}).format(value);
}

export function bytes(value) {
  if (value === undefined || value === null) return "—";
  if (value < 1024) return number(value) + " B";
  return number(value / 1024) + " KiB";
}

export function milliseconds(value) {
  return value === null || value === undefined ? "—" : number(value) + " ms";
}

export function list(values) {
  return Array.isArray(values) && values.length ? values.join(", ") : "—";
}

export function pairs(rows) {
  const box = el("dl");
  for (const [label, value] of rows) {
    append(box, el("dt", label), append(el("dd"), value ?? "—"));
  }
  return box;
}

export function table(columns, records, empty = "No records in this view.") {
  if (!records.length) return paragraph(empty);
  const header = el("thead");
  const heading = el("tr");
  for (const column of columns) {
    heading.append(el("th", column.label, {scope: "col"}));
  }
  header.append(heading);
  const body = el("tbody");
  for (const row of records) {
    const tr = el("tr");
    for (const column of columns) {
      const cell = el("td", null, {className: column.numeric ? "numeric" : ""});
      const value = column.value(row);
      append(cell, value ?? "—");
      tr.append(cell);
    }
    body.append(tr);
  }
  return append(el("div", null, {className: "scroll"}),
    append(el("table"), header, body));
}

export function column(label, key, format) {
  return {
    label,
    value: row => format ? format(row[key]) : row[key],
  };
}

export function numeric(label, key, format = number) {
  return {...column(label, key, format), numeric: true};
}

export function filterTable(label, records, getText, render) {
  const input = el("input", null, {type: "search", placeholder: "Find in this table"});
  const target = el("div");
  const count = el("output", null, {className: "muted"});
  function filter() {
    const word = input.value.trim().toLocaleLowerCase();
    const visible = records.filter(row => getText(row).toLocaleLowerCase().includes(word));
    target.replaceChildren(render(visible));
    count.textContent = number(visible.length) + " of " + number(records.length) + " shown";
  }
  input.addEventListener("input", filter);
  filter();
  return append(el("div"), actions(append(el("label"), label, input), count), target);
}

export function metricCards(cards) {
  const group = el("div", null, {className: "metrics"});
  for (const card of cards) {
    const value = el("strong", card.value);
    const label = el("span", card.label);
    group.append(append(el("div", null, {className: "metric"}), value, label));
  }
  return group;
}

export function timelineBar(start, end, span) {
  const max = Math.max(span, 1);
  const left = Math.max(0, (start / max) * 100);
  const width = Math.max(1, ((end - start) / max) * 100);
  const track = el("div", null, {
    className: "timeline-track",
    title: milliseconds(start) + " – " + milliseconds(end),
  });
  const bar = el("span", null, {className: "timeline-bar"});
  bar.style.left = Math.min(100, left) + "%";
  bar.style.width = Math.min(100 - left, width) + "%";
  return append(track, bar);
}

export function inspector(title, content) {
  $("#inspector-title").textContent = title;
  $("#inspector-content").replaceChildren(content);
  if (!$("#inspector").open) $("#inspector").showModal();
}

export function setBusy(busy) {
  $("#refresh").disabled = busy;
  $("#panel").setAttribute("aria-busy", String(busy));
}
