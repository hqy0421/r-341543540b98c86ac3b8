# PolicyPreview

Local resource-policy review for a two-entry museum website. The build manifest describes each resource and its intended stage, and declared policies identify which resources may be included or must be witnessed. A release requires both a consistent required-root inventory and a complete local browser recording when proof is required. Reader packets are sealed with their resource bytes and headers in SQLite. Only self-contained catalog assets and the printed loopback address are supported.

## Windows

Python 3.10+ (standard library only), Node 22+ for the Chrome probe. No npm or pip third-party dependencies.

From this folder in PowerShell:

```powershell
npm.cmd ci --ignore-scripts
npm.cmd run build
python policypreview.py verify build/review.zip
npm.cmd test
npm.cmd run test:browser
python policypreview.py serve --port 8123
```

Open http://127.0.0.1:8123/ exactly. Select Spring exhibitions and Public exhibition and reading room. Open a recording visit, wait for the opening resources, open the detail card, then file the recording. Refresh the operator desk and publish. Open the current reader. Select Exhibition only for a policy-hold example. The reserved illustration is a fileless identifier and is never a browser request.

The reading room is a separate entry. The queue claims the next unrecorded entry. The reader shelf allows inspecting sealed bytes and restoring an earlier delivery. The policy comparison and inventory expose decisions before a visit.

Shelf handover accounts for every active reader entry and checks sealed files against their inventory. Inspect and download an active or historical reader archive from its packet inspector. Verify an exported packet with `python policypreview.py verify-delivery build/reader.zip`.

## One joint opening for both reader entries

The **Opening confirmation** desk tab (the first tab, also opened by *Confirm both entries in one opening* on the Shelf handover view) confirms the exhibition hall (`/reader/exhibition/`) and the reading room (`/reader/library/`) in a single operator action, replacing the old one-entry-at-a-time publish sequence.

- Each of the two cards selects **its own** archive/policy (`public`, `gallery`, `quiet`) and shows the fresh plan stamp, the gate verdict and the exact filed witness the gate selects under that selection.
- The single **Confirm both entries & open shelves** button stays disabled until **every** entry is genuinely `ready` under its own selected archive. A policy hold or a missing witness on either card blocks the whole confirmation; the desk also refuses to send while a card is still loading.
- Confirmation is all-or-nothing. All plans are resolved, all gates re-evaluated and all packets built **before** any write; the blobs, packets, batch manifest, confirmation record and both shelf activations then commit in one SQLite transaction. If one entry is not ready, neither slot moves and both reader addresses keep serving the currently active deliveries.
- **Drift protection:** each item pins the reviewed plan stamp and the adopted witness receipt id. At confirmation the server re-evaluates the gate; if the plan stamp differs (`plan changed … refresh the desk`) or the adopted witness differs (`witness changed …`), the batch aborts with no batch record and the old service is preserved. Refreshing the Opening tab re-pins the current state and a new confirmation can succeed.
- **Idempotent retry:** the desk mints one `confirmation` token per confirmation attempt and keeps it while retrying the same request (it clears the token only after success or a drift/token-conflict error). The server stores the canonical request and its result keyed by token: a repeated token with the same request returns the original result with `replayed: true` and performs no second activation (the per-slot same-packet guard and the unique batch movement reinforce this). Reusing a token with a different request is rejected. Requests without a token receive a deterministic `auto-<fingerprint>` key, so identical keyless submissions are idempotent too.
- **Witness traceability:** one batch id (`batch-<fingerprint>`) records every item as `batch → entry → profile → plan → packet → receipt`. The receipt id is also stored inside each sealed packet index and is the witness the gate actually adopted (newest complete receipt by `(closed, id)`). The Opening tab's batch list and the batch inspector link the batch, each packet inspector (its *Opening batch* row) and each filed receipt; `GET /api/batches` lists batches with per-item packet/receipt/active state and `GET /api/batch/<id>` returns the enriched manifest with witness and packet details.

Canonical API call used by the tab (route aliases `batch/publish`, `batch/open`, `opening/confirm`, `confirm`, `publish-batch`, `batch-confirm`, `open-batch` and camel-case field aliases such as `entryId`, `profileId`, `planStamp`, `receiptId`/`witness` are accepted):

```http
POST /api/batch/confirm
Content-Type: application/json

{
  "confirmation": "cfm-opening-2026-01",
  "items": [
    {"entry": "exhibition", "profile": "public",
     "plan": "<review plan stamp>", "receipt": "<gate.receipt id>"},
    {"entry": "library", "profile": "public",
     "plan": "<review plan stamp>", "receipt": "<gate.receipt id>"}
  ]
}
```

The response is `{schema, confirmation, batch, created, replayed, count, items:[{entry, profile, plan, packet, receipt, changed, url, sealed}], urls}`; each `sealed` is `/sealed/<packet>/`, and the two `/reader/<entry>/` addresses redirect to those packet URLs only after the joint transaction commits. The orchestration lives in `review/batch.py` (with the `release/batch.py` re-export) and the transactional commit in `Shelf.commit_batch` in `release/store.py`; `tests/test_batch.py` covers the joint switch, per-delivery witness tracing, same-token and keyless idempotency, token reuse, the crown abort (one ready exhibition plus a policy-held library), plan/witness drift and restart persistence.

```powershell
python policypreview.py inspect --entry exhibition --profile gallery
python policypreview.py build --output build/review.zip
python policypreview.py serve --catalog sample --database state/shelf.sqlite
```

The browser test starts its own temporary database, local server and Chromium profile. Set CHROME_PATH to select a Chromium executable if the default Chrome/Edge paths are absent. Set BROWSER_EVIDENCE to write local JSON evidence at a chosen path. Tests' sample timing objects are local application fixtures while the Chrome probe records actual resource timing. The static ZIP contains reader documents, allowed bytes, headers and static audit data for each profile. To enforce response policies use the built-in HTTP server.

## Format

- `sample/build.json` contains own catalog entries, dependencies, root stage and mandatory/optional status. Assets are immutable during the desk lifetime.
- `sample/profiles.json` contains exact kind/group selectors, with allow, witness, omit actions.
- `sample/assets` contains only trusted, bundled exhibit material. No remote resources are used.
- The live preview observes local browser requests and reconciles them with server deliveries. It is a local workflow for trusted operators, and is not a general proof-of-browser or remote policy-analysis service.
