# Asset, deployment, dependency and content QA

Scope: `work/landex-site`; read-only audit except the authorized third-party license notice file. Authorization/targets: `qa-agent/qa.config.json`. No browser or CAD changes. No uploads, external messages, data creation, load testing, or hosting audience changes.

## Plan and application map

Static HTML/CSS/JavaScript site. Core assets: self-hosted model-viewer, fonts, park JPEG, brand SVG, chassis GLB, SO arm GLB. No server API, auth implementation, database, payments or upload path in the application source. Check P1 essential assets/JavaScript/3D files, P2 internal links and packaging, P3 descriptive consistency. Production probes limited to GET/HEAD at the configured hostname.

## Findings

- **P2 — fixed locally; publication pending:** The browser bundle includes BSD-3-Clause Lit modules plus MIT Three.js, gainmap-js, fflate and a meshoptimizer decoder, but only its Apache-2.0 license was shipped. Evidence: `dist/assets/model-viewer.min.js:4` (BSD marker), `:20` (Three copyright), `:1017` (fflate 0.8.2), source map from the official npm artifact. Added `dist/assets/THIRD-PARTY-NOTICES.txt` with complete upstream license texts. Versions verified from actual bundled sources: reactive-element 2.0.4, lit-html 3.2.1, lit-element 4.1.1, gainmap-js 3.1.0, fflate 0.8.2, Three.js r174, and the meshoptimizer decoder vendored by Three r174 (source copyright 2016–2022). Existing model-viewer Apache and font OFL files retained.
- **P3 — budget classification clarity:** `dist/index.html:101` calls the SO-101 leader a development arm, but places it in the Robotic arm category. `:78` and `:120` describe development gear as separate from the robot materials total. The leader's exclusion from future robot totals is unclear. No current numeric sum is wrong because every cost is TBD. Suggested fix: explicitly state leader is excluded from robot materials or place it under development gear.
- **Coverage limitation — production access:** Unauthenticated GET `/` and HEAD checks of every dist asset returned HTTP 403 at the configured production hostname. Therefore this audit did not verify production content or MIME. The Sites tool reports a public audience; the cause of the unauthenticated HTTP restriction was not determined. This is not evidence of a JavaScript defect. No access settings changed.
- **Candidate awaiting root UI test:** `dist/index.html:34` supplies a hero “Loading chassis model…” poster; only the lower CAD model has an app error listener (`dist/app.js:44`). A failed hero model/WebGL load may remain presented as loading. Not classified as a confirmed bug without browser reproduction.

## Passed checks

- JavaScript syntax: bundled runtime Node `--check` passed for `app.js`, `pricing.js`, and `assets/model-viewer.min.js`.
- HTML parse: zero duplicate IDs, broken internal fragment links, missing local src/href assets, missing CSS URL assets, or missing ARIA label/control targets.
- Materials record: 17 groups matches its initial status. Costs explicitly TBD; CAD quantities are not used as purchasing quantities. Selected SO-101 hardware and SO_ARM_100 CAD source are distinguished in `app.js:26` and README CAD section. Full robot view correctly remains upcoming.
- Model-viewer provenance: local bundle SHA-256 `8367184a607fbe07a78b650c0d359e5ebbd96f7e2b22f95f761f559b63430386` exactly matches the official npm @google/model-viewer 4.1.0 artifact. No custom vendor modification.
- Both GLBs: valid magic/version/declared length, JSON/BIN chunk boundaries, accessor extents and node mesh indices. No external image/buffer URIs or required compression decoders. Chassis: 6,137,164 bytes, 12 nodes/meshes, 151,420 triangles. Arm: 13,544,028 bytes, 41 nodes, 15 unique meshes, 258,444 unique-mesh triangles. Arm body names are exclusively arm/base/servo/gripper components; no drivetrain geometry. Arm root is `SO_ARM_100 Assembly`; six STS3215 servo bodies represented. These are CAD facts, not proof of purchased hardware.
- Font headers parse correctly: DM Sans regular/semibold v4.004 and Barlow Condensed Bold v1.408. Distinct regular/semibold files; OFL notices included. Park photo credit is linked in the page and README.
- Local HTTP: homepage GET and all 18 dist files HEAD returned 200. HTML, JavaScript, CSS, TTF, SVG, JPEG and text notices have appropriate MIME. GLBs use `application/octet-stream`, which is valid fetchable binary for model-viewer.
- Local source exposure probes: `/.git/HEAD`, `/.env`, `/.openai/hosting.json` all returned 404. Hosting manifest serves only `dist`. Narrow static secret-pattern scan found no private keys, common provider token patterns or literal API credential assignments. No credential values printed or stored.

## Not covered

Root owns browser workflows/accessibility/failure recovery. No physical-mobile performance benchmark, current security advisory service scan, or backend security testing was performed. There is no package manifest/lockfile and no backend in this buildless site. Model-viewer optional Draco/KTX decoder URLs exist in the vendor library, but the current uncompressed GLBs do not require these extensions. HEAD statuses do not prove full production asset bytes.

Raw HTTP evidence: `work/qa-http-assets-evidence.json`. Dependency source list: `work/qa-model-viewer-source-map.json`. These are QA scratch artifacts, not deployed application assets.

Sub-audit gate: **ATTENTION REQUIRED** until root resolves/reviews the content classification, reproduces or dismisses the hero error-state candidate, and integrates the production-access limitation into the overall release gate. License packaging fix is locally complete and syntax/static asset checks passed.
