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
