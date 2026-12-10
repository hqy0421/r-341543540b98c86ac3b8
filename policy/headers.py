"""Form the enforced response policy for a local document."""
DIRECTIVES = {
    "script": "script-src",
    "style": "style-src",
    "image": "img-src",
    "data": "connect-src",
}


def policy_matrix(kinds, observer=False):
    present = set(kinds)
    directives = {"default-src": "'none'"}
    for kind, directive in DIRECTIVES.items():
        enabled = kind in present
        if observer and kind in ("script", "data"):
            enabled = True
        directives[directive] = "'self'" if enabled else "'none'"
    directives.update({
        "base-uri": "'none'",
        "object-src": "'none'",
        "frame-ancestors": "'none'",
        "form-action": "'none'",
    })
    return directives


def response_policy(kinds, observer=False):
    matrix = policy_matrix(kinds, observer)
    return "; ".join(f"{name} {value}" for name, value in matrix.items())


def document_headers(kinds, observer=False):
    return {
        "Content-Security-Policy": response_policy(kinds, observer),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }


def resource_headers(content_type, checksum):
    return {
        "Content-Type": content_type,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
        "ETag": f'"{checksum}"',
        "Cross-Origin-Resource-Policy": "same-origin",
    }
