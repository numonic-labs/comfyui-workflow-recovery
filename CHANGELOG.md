# Changelog

All notable changes to this project are documented here. This project adheres to
[Semantic Versioning](https://semver.org/). Published Registry versions are
immutable.

## [Unreleased]

## [0.3.4] - 2027-01-01

### Changed

- The README now opens with recovering a workflow from a PNG, with a short demo,
  before the account setup. Its links to numonic.ai say where the visitor came
  from.
- The Registry description says what recovery needs: a ComfyUI PNG that still
  contains its embedded workflow metadata. It no longer promises the "full"
  lineage.
- `PUBLISH_CHECKLIST.md` is now a record of the completed setup, and
  `docs/CONTRACT-v0.md` describes local recovery as the only recovery path.

### Fixed

- The warning for an image that has only a UI workflow chunk told users to try
  "Enhanced recovery", which was removed in 0.3.0. It now says that prompt and
  model details may be incomplete.

## [0.3.3] - 2026-12-04

### Security

- **`Extract Workflow Lineage` could read a PNG outside ComfyUI's folders.**
  When the input folder had no images, the `image` widget became free text, and
  a path ComfyUI refused was used as-is (older ComfyUI did not check it at
  all), so a submitted prompt could make the node open any PNG the process
  could read and return its embedded workflow metadata. Paths are now resolved
  with symlinks followed and accepted only inside ComfyUI's input, output or
  temp folder (the folders its own `name [output]` / `name [temp]` annotations
  resolve to); anything else is refused, with no fallback. The node also has
  `VALIDATE_INPUTS`, so bad values fail before it runs. Present since 0.3.0.
  Thanks to the Comfy Registry review for the report.
- **A small crafted PNG could exhaust memory.** Compressed text chunks (`zTXt`,
  compressed `iTXt`) were inflated without a limit, including chunks the node
  does not use, so a 130 KB file could expand to 128 MiB and a 100 MB file to
  about 100 GiB. Inflation is now capped at 32 MiB per chunk and 64 MiB per
  file, repeated keywords are skipped before inflating, and the reader stops
  after 8 unreadable compressed chunks. Present since 0.1.0.
- `Extract Workflow Lineage` no longer opens anything that is not a regular
  file (a named pipe in the folder made it wait forever), skips files over
  256 MiB, and no longer includes the file's full path in its warnings.

### Fixed

- Unusual but valid JSON in the embedded metadata no longer stops the node with
  an error: non-finite or over-long numbers as the seed, `_meta` or `nodes`
  fields of the wrong type, and very deeply nested graphs are now handled, and
  metadata that is not a JSON object is reported as "no metadata".

## [0.3.2] - 2026-11-16

### Fixed

- Same fix as 0.3.1, which the Registry's security scan flagged and never made
  available: `Save Video to Numonic` no longer reports a raw `TimeoutError` when
  the confirm step is slow (see 0.3.1 below for the behaviour). 0.3.2 drops the
  redundant `socket` import and reads environment variables by fixed name only,
  matching 0.3.0's code patterns. No behaviour change from 0.3.1.

## [0.3.1] - 2026-11-16

### Fixed

- **`Save Video to Numonic` reported a `TimeoutError` although the asset was
  created.** The confirm step (server downloads the file, extracts lineage,
  creates the asset) shared the 20 s default timeout and exceeded it for clips of
  20 s or more. Confirm now has its own default of 120 s, configurable with
  `WORKFLOW_RECOVERY_CONFIRM_TIMEOUT` (a value you set is used as-is; when
  unset the default is never lower than `WORKFLOW_RECOVERY_HTTP_TIMEOUT`).
  Timeouts in any phase now raise a clear
  upload error (naming the variable to raise, and for confirm, noting the asset
  may already exist and that re-running is safe) instead of a raw `TimeoutError`.
  No workaround variable is needed any more.

## [0.3.0] - 2026-08-12

### Added

- **`Save Image to Numonic`** and **`Save Video to Numonic`** graph nodes —
  drop-in replacements for the stock *Save Image* / *Save Video* that ingest the
  generated asset (real bytes, with ComfyUI lineage) into your Numonic library
  and return the gallery link.
  - Type-agnostic three-phase upload core (`upload_client.py`) against Numonic's
    dedicated ComfyUI ingest endpoints: `POST /comfy-lineage/asset/signed-url` →
    direct-to-storage `PUT` → `POST /import/comfyui/confirm-upload` → gallery
    link (`url`) returned by the server. Auth with a `write` or `comfy-ingest`
    scoped key. Friendly surfacing of `401/403` (key), `413` (storage full),
    `429` (rate).
  - Host-configured credential (`credential.py`): `NUMONIC_API_KEY` env or
    `~/.numonic/config.json` — never a node widget (no key leakage into saved
    workflows or output files). `NUMONIC_APP_URL` / `NUMONIC_API_URL` overrides.
  - Image: self-encode PNG with `prompt` + `workflow` tEXt chunks (mirrors
    `SaveImage`). Video: reuse ComfyUI's own `VIDEO.save_to()` PyAV primitive
    (workflow embedded), upload, then delete the temp file. Metadata is written
    exactly as native `SaveVideo` (top-level `workflow` + `prompt`) so Numonic's
    video extractor recovers lineage; guarded by a `save_to` presence check with
    a clear "update ComfyUI" message on older builds.

### Fixed

- **Seed recovery on modern Flux / custom-sampling workflows.** Local recovery
  read the seed only from the classic `KSampler.seed` input, so workflows using
  `RandomNoise` → `SamplerCustomAdvanced` (the dominant Flux pattern, incl.
  Flux 2) reported `seed: null` even though the seed was embedded in the image.
  `lineage.py` now also reads `RandomNoise.noise_seed`. Verified against a real
  Flux 2 dev generation. Classic `KSampler` recovery is
  unchanged. A `noise_seed` supplied via a *link* from another node still does
  not resolve (graph-link following remains out of scope).

- **Core ComfyUI nodes are no longer mis-reported as custom nodes.** The
  `custom_nodes` list was matched against a hand-maintained set of built-in
  `class_type` names that predated the Flux / custom-sampling era, so on the
  stock ComfyUI Flux 2 template *every* built-in — `RandomNoise`,
  `KSamplerSelect`, `SamplerCustomAdvanced`, `FluxGuidance`, `Flux2Scheduler`,
  `EmptyFlux2LatentImage`, the `Primitive*`/`ComfySwitchNode` helpers — was
  listed as third-party (10 out of 10 false positives). Classification now
  derives the built-in set from the image's own UI workflow graph, which stamps
  each node with `properties.cnr_id` (`"comfy-core"` for built-ins), walking
  subgraph definitions too. This cannot go stale as ComfyUI adds core nodes.
  Images carrying no workflow chunk fall back to the previous static list.

### Removed

- **Enhanced recovery** (hosted image-inspect) — `inspect_client.py`, the
  `POST /recover` route, and the `inspect_url` / `enhancedRecoveryAvailable`
  config. Local recovery is unchanged.
- **The browser sidebar panel**, in full. `web/` (the frontend extension and its
  CSS), `save_client.py`, `routes.py` (both the `GET /status` and
  `POST /save` routes), and the `WEB_DIRECTORY` registration are all gone; the
  pack now ships **graph nodes only** and registers no server route. Rationale:
  the panel duplicated `Extract Workflow Lineage` — it was a second, untested
  reimplementation of the parser in JavaScript that had to be kept in lockstep
  with `lineage.py` — and its one unique affordance, the lineage-save button,
  targeted an endpoint that was never deployed. Recovery is unchanged: point the
  node at an image and wire its outputs to a text-preview node, exactly as the
  save nodes' `gallery_url` is displayed. Config members that existed only for
  the panel (`save_url`, `connect_url`, `client_settings`, and their
  `WORKFLOW_RECOVERY_SAVE_URL` / `WORKFLOW_RECOVERY_CONNECT_URL` overrides) are
  removed; `WORKFLOW_RECOVERY_HTTP_TIMEOUT` remains.

### Notes

- Zero runtime dependencies preserved (stdlib + ComfyUI-provided PIL/PyAV only).

## [0.1.0] - 2026-07-08

### Added

- Initial node pack:
  - `Extract Workflow Lineage` graph node (local-first; opt-in enhanced recovery).
  - Sidebar tab: drop an image → recovered prompts / models / LoRAs / custom
    nodes / seed / sampler.
  - Three server routes under `/numonic/workflow-recovery`: `status`,
    opt-in `recover` (enhanced), opt-in authenticated `save`.
  - Local, zero-dependency PNG metadata reader (`tEXt` / `zTXt` / `iTXt`).
  - GitHub Actions: CI (`comfy node validate` + unit tests) and Registry
    publish on release.
  - MIT license, contribution model, OSS-cleanliness release gate.
  - Icon and banner assets.
