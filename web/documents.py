"""Render the museum document from approved, reachable catalog members."""
from html import escape

from policy.headers import document_headers


def attr(value):
    return escape(str(value), quote=True)


def meta(name, content):
    return f'<meta name="{attr(name)}" content="{attr(content)}">'


def resource_model(plan):
    result = []
    for name in plan.members:
        asset = plan.asset(name)
        req = plan.requirements[name]
        result.append({
            "id": name,
            "file": asset.file,
            "kind": asset.kind,
            "title": asset.title,
            "stage": req.stage,
            "level": req.level,
        })
    return result


def head_tags(resources):
    tags = []
    for row in resources:
        if row["stage"] != "opening":
            continue
        url = "assets/" + attr(row["file"])
        if row["kind"] == "style":
            tags.append(f'<link rel="stylesheet" href="{url}">')
        elif row["kind"] == "script":
            tags.append(f'<script defer src="{url}"></script>')
    return tags


def item_markup(row):
    title = escape(row["title"])
    url = "assets/" + attr(row["file"])
    kind = attr(row["kind"])
    stage = attr(row["stage"])
    identifier = attr(row["id"])
    attributes = f'data-kind="{kind}" data-stage="{stage}" data-id="{identifier}"'
    if kind == "image" and stage == "opening":
        return f'<figure {attributes}><img src="{url}" alt="{title}"><figcaption>{title}</figcaption></figure>'
    if kind == "data" or stage == "detail":
        return f'<p {attributes}><a href="{url}" data-resource="{url}">{title}</a></p>'
    return ""


def render_document(plan, session=None):
    resources = resource_model(plan)
    head = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        meta("viewport", "width=device-width, initial-scale=1"),
        meta("build", plan.bundle.version),
        meta("entry", plan.entry.id),
        meta("plan", plan.stamp),
        "<title>" + escape(plan.entry.title) + "</title>",
        *head_tags(resources),
    ]
    body = [
        "</head><body><main>",
        "<header><small>" + escape(plan.bundle.name) + "</small></header>",
        "<h1>" + escape(plan.entry.title) + "</h1>",
    ]
    if session:
        head.extend([meta("session", session.id),
                     '<script defer src="/static/observer.js"></script>'])
    for stage, label in (("opening", "Exhibition"), ("detail", "Reading room")):
        fragments = [item_markup(row) for row in resources if row["stage"] == stage]
        if any(fragments):
            body.append("<section><h2>" + label + "</h2>")
            body.extend(fragments)
            body.append("</section>")
    if session:
        body.extend([
            '<section aria-label="Recording controls">',
            '<button id="detail" type="button">Open the detail card</button>',
            '<button id="finish" type="button">File this recording</button>',
            '<output id="session-status" aria-live="polite">Opening exhibition</output>',
            '<pre id="detail-content"></pre></section>',
        ])
    body.append("</main></body></html>")
    return "\n".join(head + body).encode("utf-8")


def document_packet(plan, session=None):
    return {
        "body": render_document(plan, session),
        "headers": document_headers(plan.kinds, observer=session is not None),
        "resources": resource_model(plan),
    }
