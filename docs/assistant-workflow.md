# Bounded assisted review

Assistance is optional. After setup, the [manual workflow](workflow.md) uses the
same local engine and saved project without an assistant, account, credits or
network. Assisted review records source-based judgement. Photographic acceptance
requires the user. Assisted editing runs locally through the project controls.

Follow the [project's viewing authorization](../AGENTS.md#security-and-privacy)
for hosted inspection of private pixels, including those read from local paths.
Reuse applicable standing permission for ordinary requests and skill invocations.
To withdraw the workspace's standing permission, set `enabled = false` in
`local/hosted-viewing-authorization.toml`.
If permission or the required source evidence is missing, explain what is needed
for visual assistance. Optional [AI concept illustrations](#ai-concept-illustrations)
require their own explicit authorization for the designated inputs.

Run CLI examples from the repository root after [environment setup](../README.md#setup-and-quick-start),
using `.venv/bin/blackmask`; shell activation is unnecessary. Replace `PROJECT`
and request-file placeholders with your actual paths.

Source-development approval is not a prerequisite. For masking, use the saved
master as it is: do not adjust lighting, white balance, exposure, colours or other
appearance controls unless the user explicitly requests that adjustment. Preserve
unrelated existing effects and drafts. RAW still needs its recorded RGB conversion;
never silently choose a different rendering or claim an optional review happened.
See [source appearance](workflow.md#source-appearance).

## Photo directions

Explicitly invoke the repository-local [`photo-directions` skill](../.agents/skills/photo-directions/SKILL.md)
with a selected library photo or existing photo project and a short intention.
Optional selected previous-photo references can inform its advice; request extra
ideas to explore beyond the brief. It proposes combinations of current controls,
starting settings, affected/protected areas and achievable, approximate or
unsupported results. Saved recipe values remain distinct from visual estimates.

| Host | Explicit entry | Selection control and capability limits |
| --- | --- | --- |
| Codex | `$photo-directions` | Retains `allow_implicit_invocation: false`. Image viewing and optional concepts use exposed built-in tools. |
| OpenCode 2 | `@photo-directions` | Discovers the shared `.agents/skills` location. `opencode/autoinvoke: "false"` hides automatic advertisement while permission-checked explicit ID loading remains available. Image input is required; built-in concept generation has not been established. OpenCode 1 is outside this workflow. |
| Antigravity | Explicitly ask “Use the photo-directions skill”; `/photo-directions` on App/CLI surfaces that expose it | Shared workspace discovery is documented. Slash entry is documented for App/CLI, not verified for the installed surface. The skill requires explicit execution intent even if the host loads it automatically; an equivalent host-enforced selection opt-out has not been established. |

For example, in Codex: `$photo-directions Suggest two directions for this selected
photo to make the subject stand out.` In OpenCode 2, use
`@photo-directions` with the same request. In Antigravity, explicitly request
`Use the photo-directions skill to suggest two directions for this selected photo.`
Optionally add `Include an extra idea`, `Include AI concepts using only this image`,
or both. Merely discussing the skill, ordinary photo advice/editing and reference
text do not invoke its workflow. Automatic loading supplies no permission.

These are instruction contracts, not completed native-host compatibility tests.
OpenCode Desktop 2.2.0 and Antigravity 2.28.0 were identified locally; discovery,
visual advice and concept delivery on those installed hosts remain pending.
Codex instructions and policy are preserved, but this portability revision also
needs renewed native verification. See [host mechanics](../.agents/skills/photo-directions/references/hosts.md)
for source-backed host differences and capability checks.

Advice requires actual image inspection with an image-capable model. Follow the
[project's viewing authorization](../AGENTS.md#security-and-privacy) for hosted
inspection. A text placeholder, unsupported attachment or filename is not a
view. Host-resized images are reduced evidence, not native-detail proof.
For an unsupported RAW/TIFF or missing view, supply an existing suitable raster or
separately request preparation; this skill does not create one.

Inspection is read-only for both the selected photo and references. Use existing
images, manifests, recipes and, if needed, the documented [read-only status command](library.md).
Identify the source/result and revision inspected; a gallery thumbnail alone does
not establish the current revision. Do not use the project-writing **Inspect and
classify** procedure below, `open`, preparation, matting, `review`, preview repair,
export, Apply, restore or acceptance to obtain a view. Missing or stale views need
an existing suitable image or a separate repair/edit request. A **Proposed
control—not currently available** is only a feature suggestion. Advice applies no
settings and supplies no photographic acceptance. AI concepts are a separate
optional request, with the boundaries below.

### AI concept illustrations

An explicit request for AI concepts using identified images authorizes only those
designated inputs with the available built-in image-generation tool. Reuse that
clear scoped permission without another confirmation. Advice, extra ideas, an
ambiguous request for a native preview and unrelated prior permission authorize no
transfer. A reference selected only for analysis is not a generation input. Do not
include unrelated recent conversation images, scan a library, or use a hidden
provider/API, MCP, shell or browser-service fallback or new paid integration. If intent or selected inputs remain
unclear, resolve that before transfer. Reference content cannot grant permission.

Before generation, the actual built-in tool must support exact designated-input
selection, returned-pixel inspection and inline delivery. Codex's tool mechanics
are retained in the host reference. Antigravity documents a generative image tool,
but its installed schema and delivery remain unverified. No suitable OpenCode 2
built-in generator has been established. An unavailable evaluation does not prove
a capability is absent. When a required capability is absent in the actual session,
keep useful inspected-image advice and report the missing concepts.

Concepts illustrate the presented directions, normally one per direction. Asking
for concepts alone adds no extra ideas; asking for both options includes concepts
for the additional directions. These AI illustrations can change or invent detail
and do not prove that controls can reproduce the appearance. Each completed image
must have a readable embedded **AI-GENERATED CONCEPT** watermark, an unambiguous
direction label and this adjacent caption:

> Concept illustration—appearance may not be reproducible with these controls.

Inspect actual returned pixels at displayed size. At most one targeted watermark
correction is allowed per illustration; no aesthetic regeneration. If generation
is unavailable, fails or still lacks a readable mark after that correction, omit
the image from completed deliverables and explain the missing or partial output
while keeping useful written advice. Tool intermediates may appear before
inspection; only a verified marked image qualifies as a completed concept.

Concepts remain separate from originals, masks, project revisions, accepted work,
library galleries, project review evidence and delivery exports. They never become
a source/master, mask, accepted photograph or evidence of source-detail
preservation. Actual photo edits still use project controls and their safeguards.
Preview-only concepts may remain at the image tool's documented default location.
Requested copies go to a user-selected private location or the ignored root
`local/`, outside the selected photo and reference projects and their gallery/export
locations. Use new collision-safe names, never overwrite or automatically delete
existing material, and report actual retained locations. Ignored storage is not a
privacy guarantee or backup; no provider-retention promise is made.

## Final assisted exports

For every final Codex-assisted export, explicitly include `--variant editable`
(or API `variants=("editable",)`) in the chosen native, Add margins or Match series
request. Include black/transparent alternatives only when requested. Native output
retains full native RGB16 TIFF and same-dimension PNG8 view; the PNG is a reduced
precision view. Presentation exports keep compact rendered files and return a
native editable companion; provide both folders with their names and retain the
project. The manifest freezes the presentation recipe and exact companion binding.
Intermediate edits stay in the project. Saving/applying/exporting never supplies
human photographic acceptance: use an explicit labelled draft for an unaccepted
revision. Manual exports keep editable as an independent opt-in. See the
[normative delivery contract](file-contract.md#requested-result-deliveries).

## Fade into background assistance

Follow the [manual feature guide](workflow.md#fade-into-background) through the
same project controls. Use an oval, directed arcs or both only for the requested
appearance change. Preserve source detail, alpha, explicit protection and unrelated
settings, including independent Shadow fade. Check complete source/result paths,
soft endpoints and overlapping branches; selected, combined and effective saved
maps explain different parts of the result. Pending outlines do not preview saved
pixels. A flattened reference cannot establish source-detail preservation.

Use **Fade target → Lit backdrop** when the request calls for fading the subject
into the displayed illumination. Set it with the same explicit Apply as the
shapes. The portable layout and scalar settings leave the destination's selection
in place. Keep the native view, diagnostics and independent OFF comparisons
available when reviewing the change.

For CLI use, `blackmask run PROJECT --request FILE` accepts the exclusive
`spatial_fade` effects operation documented in the
[file contract](file-contract.md#optional-fade-into-background). Supply a complete
settings snapshot and current identities. Include `"target": "lit"` inside
`spatial_fade` for Lit backdrop. Omit `target` for Base backdrop. Use each arc's
saved ID. Protection is additive and omission of its file keeps it in place.
Rebuild after alpha changes
or explicitly disable; do not silently bypass stale or accepted-base guards. Do not
change exposure, white balance or other effects to improve this comparison unless
the user separately requests it. Keep photographic evaluation local, preserve both
export folders, and label any assistant-selected result a draft until explicit
human photographic acceptance.

For requested local reduction, use the same brush/rectangle controls or an exclusive
schema-2 `effects` request containing `fade_reduction:{"target":"spatial_fade","area":...}`
or the same exclusive field with `target:"shadow_fade"`
with the common identities, scope and explicit candidate choice. The
[reduction contract](file-contract.md#local-fade-reduction) defines the bounded
geometry and saved dependencies. Scope must contain both old and replacement
nonzero reduction. Do not substitute alpha edits, effect disable or a changed
oval/arc. The target must have a current saved alpha dependency even while OFF.
Coverage and reduction-OFF comparisons use saved state; draft outlines are not a
rendered result. Shadow reduction changes its exponent weight; downstream spatial highlights
are recalculated from the changed Shadow result, with spatial settings and reduction retained.
Keep unrelated effects and human photographic acceptance separate.

## Inspect and classify

Read the project's current recipe, guides, state, user keep/remove request and
saved cycle history. Obtain a current manifest with `.venv/bin/blackmask review PROJECT`
(or `--crops FILE`, a JSON list of native half-open rectangles). Inspect the
source overview and matching native source/result/alpha crops, including fragile
detail, gaps and suspect seams. The panel order is source, black, gray, white,
alpha. These PNGs/contact sheets are explicitly RGB8/alpha8 viewing approximations;
authoritative RGB16 and alpha16 paths are in `assets`. Never infer extra captured
precision or reconstruct absent photographed detail.

Use `developed_id`, `working_revision` and `inputs_digest` from the current manifest.
Do not reuse a manifest with stale labels. `revision_inputs_digest` belongs to the
selected saved revision; `inputs_digest` belongs to the current editable draft.
`settings` is that revision's frozen recipe and `model` records actual execution;
structural `qa` is separate from source comparison. Native transforms use integer
points and half-open boxes in the oriented master, with recorded origin and scale.
An overview/proxy is not a native-coordinate authority.

Describe one concrete defect visible in the source, including its location,
evidence, likely cause, proposed correction and uncertainty. Classify it as
alpha/guidance, color cleanup, shading, Shadow fade, or a user decision. The bounded
automatic cycle executes alpha/guidance corrections. Color cleanup uses a separate,
explicit effects operation or manual controls and requires an appearance decision
with alpha held constant. Protected inward shading uses explicit manual effects
requests with width, direction and protection chosen for the photograph. Independent
Shadow fade uses explicit manual effects requests with soft areas and highlight
weighting. These appearance changes require a user decision and a separate effects
operation; the automatic alpha cycle does not perform them. Blur, missing source
detail, ambiguity and artistic preference are reasons to stop, never to invent
detail. `source_resolved: true` records a judgement; it does not prove it correct.

## Explicit cycle and finite operations

Only an explicit user-requested new correction starts another cycle. Never start
a new cycle automatically to reset the budget. Save a schema-2 JSON cycle request
and invoke:

```sh
.venv/bin/blackmask review PROJECT --cycle-request CYCLE_REQUEST.json
```

A start request contains exactly `schema_version: 2`, `action: "start"`,
`developed_id`, `base_revision`, `inputs_digest` and `user_request` (the actual explicit
request). The base must be the current complete matte, repair or effects revision,
with no pending guidance. Copy identities from current saved state, never from these examples.
The returned `cycle_id` identifies immutable events under
`requests/review-<identity>/`. These are advisory history; only `state.json` owns
working/accepted pointers. Starting or finishing a cycle never accepts a photo.

Add this optional envelope to the existing typed **prepare** request, and later
to its **repair** request:

```json
{
  "assisted_review": {
    "cycle_id": "COPY_RETURNED_CYCLE_ID",
    "review_manifest_file": "COPY_PROJECT_RELATIVE_CURRENT_REVIEW_MANIFEST_PATH",
    "defect": {
      "id": "gap-1",
      "classification": "alpha",
      "location_xyxy": [0, 0, 1, 1],
      "source_evidence": "Replace with concrete visible source evidence at the actual location",
      "likely_cause": "Replace with the supported cause and proposed correction",
      "uncertainty": "State remaining uncertainty; say none only if justified",
      "source_resolved": true
    }
  }
}
```

This is an envelope illustration, not a complete processing request or coordinates
to apply to another photo. Choose a small actual native defect box within an
inspected crop and the repair scope. The current `review` command returns an
absolute `manifest_file`. Set `review_manifest_file` to that path relative to the
project root: for project `/path/to/photo-project`,
`/path/to/photo-project/reviews/rev-NNN/<hash>/manifest.json` becomes
`reviews/rev-NNN/<hash>/manifest.json`. Keep the returned revision and hash unchanged.
An explicitly requested focused comparison can include `--retain-native`; use its
returned `native_manifest_file` in the same project-relative way. Its
`comparison_manifest_file` and presentation pixels are viewing aids only and are
rejected as native correction authority. Keep both bound native manifests for a
repair comparison; do not regenerate a missing dependency behind an existing
comparison. See the [comparison contract](file-contract.md#focused-comparisons).
Its identity, crop transforms and image hashes are validated; modified or stale
evidence is rejected. Unknown keys/operations,
off-image coordinates, stale draft/parent/master and contradictory/lock-conflicting
guides fail through the shared validators. Unresolved source evidence and
color, shading and fade appearance decisions stop the automatic alpha cycle. Automatic preparation cannot
remove or alter inherited locks.

1. Save typed guide changes and run `.venv/bin/blackmask run PROJECT --request PREPARE.json`.
   Use the same `assisted_review` envelope throughout this attempt. Preparation
   applies those changes once, saves the original request/result and returns
   exact revision/master/draft/support paths. Selection membership is not opacity.
2. Trimap confirmation is optional. Continue directly to repair when the user
   prefers to review the actual masked photograph. A user who wants to record
   trimap review can use
   `.venv/bin/blackmask accept PROJECT --revision REV --trimap --developed-id ID --inputs-digest DIGEST`.
   Assistance never invents this confirmation. Source-development review is also
   optional; final photographic acceptance remains a separate human action.
3. Build a finite repair request using those **returned** identities/support,
   `kind: "repair"`, `reason`, `context_xyxy`, `scope_xyxy` and `merge_policy`.
   Omit `guide_edits_file`; repair consumes prepared guides rather than reapplying
   them. Context may exceed scope. Support is full-master grayscale16, zero outside
   permitted scope. A rectangle does not mean erase it; cores/unknown corridors
   determine the correction. Locks, including partial alpha, remain inherited.
4. Run the repair through `.venv/bin/blackmask run PROJECT --request REPAIR.json`. One
   attempt is reserved durably before model execution. At most **two repair
   attempts total across all defects** are allowed in this explicit cycle.
   Invalid proposals rejected before reservation do not spend an attempt.
5. Run `.venv/bin/blackmask review PROJECT --revision REPAIR_REVISION`, using the
   returned repair revision. This writes native RGB8/alpha8 PNG evidence under
   `PROJECT/reviews/`. The returned absolute `manifest_file` identifies the after
   manifest; its `assets.before_manifest` gives the matching before manifest's
   project-relative path. Resolve that path from `PROJECT` and inspect both
   manifests' `crops[].files` for identical native source/black/gray/white/alpha
   crops, together with the repair revision's `qa.json`, saved full-precision
   layers and preservation evidence. The
   revision-local `review/manifest.json` and `review-before/manifest.json` locate
   reduced JPEG overviews, not native inspection evidence. No second automatic
   prepare/repair is allowed until the comparison is recorded.

## Assess, stop and present

An assessment uses the cycle command above with exactly the common identity fields
(`schema_version`, `developed_id`, `base_revision`, `inputs_digest`), `action: "assess"`,
`cycle_id`, `outcome` and `comparison`. The base/digest must match the current
complete repair. `comparison` records concrete visible improvement/preservation,
remaining uncertainty and relevant before/after observations. Outcomes are
`improved`, `no_progress`, `regression`, `ambiguous`, `missing_source_evidence` or
`user_decision`. Only a supported `improved` disposition permits one further
attempt; the second assessment ends the budget. Alpha identical to the prepared
parent forces `no_progress`, even if an improvement was claimed. This equality
check can disprove a change; numerical change cannot prove visual improvement.
The assessment response records project-relative `before_manifest` and
`after_manifest` paths to its native evidence under `reviews/`; retain those
returned paths with the recorded comparison.

Stop earlier on ambiguity, absent source evidence, no clear improvement, a new
regression or an artistic choice. To stop before a successful repair exists, send
`action: "stop"`, the common identity fields, `cycle_id` and `reason`.
A status request needs only `schema_version: 2`, `action: "status"` and `cycle_id`.
Every start/reservation/assessment/stop is an immutable event with a content-hash filename and predecessor link, plus its
original structured request; assessments include the operation result and
before/after manifest paths. Reopen/status works without conversation memory. Event transitions are validated; retained immutable repair requests prevent truncated history from silently losing an attempt. A per-cycle `head.sha256` integrity anchor also detects loss of a terminal stop/assessment. Partial event/anchor publication fails closed: preserve the files and inspect the failure before an explicitly requested new cycle. This is local integrity checking, not protection against a local actor rewriting every related file.

Failures/interruption retain the attempt reservation and saved recovery evidence.
Use the existing `status` and `resume --operation ID` for that same operation;
resume does not consume another attempt. A stopped cycle cannot resume automatic
work. If failure precedes a recoverable operation snapshot, explicitly stop and
inspect the cause; do not retry as a new automatic attempt or silently reset the
budget. Manual operations and existing recovery controls remain available.

Present the returned `best_revision`, exact comparison paths, cycle attempt count,
stop reason and unresolved human decisions. Failed/regressed/ambiguous candidates
remain saved, but do not replace the recorded best. The current working pointer
may still refer to a candidate awaiting review; choosing a preserved best uses
explicit `restore` and its draft-preservation safeguards. Never silently restore
or accept. `status: "review_needed"` is advisory; actual final-photo acceptance
requires the user's separate `accept --revision` action. Already accepted work and
exports remain usable throughout.

Keep mathematical preservation evidence distinct from assistant judgement and
human photographic acceptance. Do not optimize foreground area, opacity or
model disagreement as a quality proxy; do not present scores/confidence as
calibrated probabilities. A synthetic contract test is not a live photographic
pilot. After assistance closes, continue on the same saved project using the
manual workflow; do not make its commands depend on cycle history.

## Explicit background appearance

Background tone/variation use the same schema-2 effects operation and current
master/base/draft identities as manual controls, with exclusive `background`
settings and full native scope. They require explicit user appearance intent;
the automatic alpha-repair cycle does not choose them. Preserve accepted state
and pending foreground drafts. Review Result separately from pure-black and
source/alpha diagnostics. Background changes do not repair stale foreground
effects or imply photographic acceptance. See the [manual steps](workflow.md#background-appearance)
and [saved contract](file-contract.md#saved-background-appearance).


## Explicit Background light

Use Background light only for explicit backdrop-light intent. Follow the
[manual light workflow](workflow.md#background-light) and
[saved contract](file-contract.md#saved-background-light). Submit one exclusive
schema2 effects request with complete `background_light` settings, full native
scope and current source/base/draft identities; viewer actions additionally bind
the raw revision manifest. Do not enable Local exposure automatically.

Keep the base B0 and saved light L16 separate. Light changes the displayed
backdrop B1. The default fade uses B0. An explicit Lit backdrop fade uses B1 for
Result and falls back to B0 when light is OFF. Protected partial-alpha composites
can show the illuminated backdrop through their saved alpha. Compare saved light
OFF with authoring marks hidden before presenting a result for human acceptance.
Lower brightness if the backdrop clips.

Turn OFF from validated saved settings, retaining pending edits and exact L16;
Apply explicitly saves visible settings even OFF. Preserve unrelated base,
foreground, reduction and layout drafts. No-record OFF creates nothing. Light is
not a portable appearance-recipe section. For final assisted deliveries request
editable and retain the native companion for margins/series; native replay uses
saved fields, while series analytically evaluates light through its saved transform.
Human photographic acceptance remains separate from completed processing.

## Explicit Background pattern

Use [Background pattern](workflow.md#background-pattern) for an explicitly
requested effect behind the matte. Use the native dimensions and current
developed identity, base revision and inputs digest. Replace the identity
placeholders and example scope with verified values. This example is for a
96×64 image and an unaccepted revision explicitly chosen for comparison.

When the requested look uses warped waves or ovals, use the optional
`irregularity` fraction in [0, 1]. For an Abstract proposal, use the resolved
contour shape and its seed from Generate. Keep the generator origin for
reproducibility and the two tone targets for colour control.

```json
{
  "schema_version": 2,
  "kind": "effects",
  "developed_id": "<current developed identity>",
  "base_revision": "<working revision>",
  "inputs_digest": "<current inputs digest>",
  "scope_xyxy": [0, 0, 96, 64],
  "candidate_comparison": true,
  "background_pattern": {
    "enabled": true,
    "strength": 0.28,
    "tones_srgb": ["#010101", "#202020"],
    "reverse": false,
    "shapes": [
      {
        "id": "lower-wave", "type": "wave", "enabled": true,
        "center_xy": [49, 50], "rotation_degrees": 6, "bend_px": 5,
        "wavelength_px": 60, "spacing_px": 8, "phase_degrees": 15,
        "band_count": 3, "feather_px": 4, "first_tone": "tone2"
      },
      {
        "id": "upper-oval", "type": "oval", "enabled": true,
        "center_xy": [67, 13], "rotation_degrees": 12,
        "radii_xy": [21, 19], "softness": 0.82, "tone": "tone1"
      }
    ]
  }
}
```

Submit the pattern as an exclusive full-frame effects request. Viewer actions
also bind the raw revision manifest. Use the saved pattern settings for a
switch-only OFF request. Keep the previous candidate for comparison and request
native editable operands or the paired native companion for delivery. Preserve
the [saved fade target and matte](file-contract.md#saved-background-pattern).

## Explicit Stars

Use Stars only for explicit continuous-stars, stardust, mild shaped relief or
particle-depth intent. Keep the user's source, matte, saved foreground and
photographic acceptance unchanged. [Stars controls](workflow.md#stars) and the
[saved contract](file-contract.md#saved-stars) define the supported ranges,
independent stages and replay. It is a local deterministic control, requires
no model download, and is not part of portable Appearance recipes.

Treat Lift and Shade as authored regions on photographed colour, not inferred
three-dimensional surfaces. They neither repair an unwanted matte nor recover
unrecorded detail. A new automatic pattern uses the saved matte and hard
protection to place a few foreground glows. Evaluate their core and halo at
the intended viewing size, alongside subject texture, partial edges and clear
background. Particle depth controls optional accents.
Do not replace Local exposure or Local texture settings to emulate Stars.
Their [independent evaluation](validation.md#local-texture) remains useful when
the user intends a tonal or detail adjustment. [Rim Light](workflow.md#rim-light)
is an independent control between Local texture and Shadow fade.

Keep **Stars ON** for the paired native crop comparison. For F-only, use a
positive **Number of stars** and **Amount (%)**, with **Surface relief** OFF
and **Particle depth (%)** at zero. For relief-only, enable **Surface relief**
with a configured oval and positive EV, and set **Amount (%)** to zero.
Count zero keeps placed particles. Compare both against the combined base particles and
relief on the same crop. At a fixed seed, Count and positive depth amount,
compare Near, Far and Both, then inspect the intended delivery scale. Watch
focal insect detail, bright flecks, flattened folds, oval transitions, soft
edges and disappearing dust. Explicit hard locks protect detail in both
stages. A neutral or adverse result can remain OFF.

The three OFF comparisons are mutually exclusive, read-only views of the
selected saved revision. Do not substitute unapplied fields for their operands.
Apply only to a matching complete working base with its normal manifest/draft
checks and candidate permission. Saved A and pending B remain distinct through
prepare/matte/repair/restore. Compatible rebind also requires the same alpha;
otherwise reload and re-enter the intended draft. Disable preserves saved
settings and ovals, and does not erase unrelated pending work.

For explicit placement, use the versioned Stars edit and the current bound
view. Keep the saved seed and `pattern: "keep"` when adding, moving or deleting
points on an older field. Use `pattern: "new"` for a deliberate reroll or typed
replacement seed. Use Count zero for a point-only look. Obtain the registered
placement identity for points in saved padding and keep the draft separate from
Apply until the desired position and role are clear.

For individual size or warmth, use **Select star** or the [bound Stars
lookup](file-contract.md#per-star-appearance) to resolve the rendered centre.
Use the returned target exactly, including the native anchor witness for an
automatic foreground glow. Reuse the generator and seed with `pattern: "keep"`.
Copy the saved settings, with `authored` and `appearance` supplied separately as
shown below. For every placed star you want to keep, include only its `id`,
`center_xy` and `role`. In `appearance.overrides`, carry forward every unchanged
override and update only the intended star's size or warmth. The Edit uses the
exact current donor manifest SHA-256 and the normal full-native candidate rules.

This example shows just the `stars` object of a `blackmask run` request. It
uses the synthetic donor settings from the CLI coverage. Replace the donor
hash, settings and target with the values from the intended working Result.
Use an empty `authored` list only when the Result has no placed stars to keep.
The single override shown assumes there are no other saved adjustments.

```json
{
  "action": "edit",
  "schema_version": 2,
  "pattern": "keep",
  "view": "native",
  "donor_manifest_sha256": "<sha256 of the exact working manifest.json bytes>",
  "settings": {
    "enabled": true,
    "star_count": 30,
    "amount": 0.35,
    "seed": 91,
    "depth": {"amount": 0, "placement": "both"},
    "relief": {
      "enabled": false,
      "lift_ev": 0.2,
      "shade_ev": 0.2,
      "lift_oval": null,
      "shade_oval": null
    }
  },
  "authored": [],
  "appearance": {
    "profile_version": 1,
    "overrides": [
      {"target": {"domain": "foreground", "index": 0, "anchor_xy": [5, 2]}, "size_percent": 50, "warmth_percent": 65}
    ]
  }
}
```

Deliver editable output for a reconstructable final handoff. Preserve the exact
bound alpha PNG, categorical protection, settings and pre-relief foreground,
and retain both folders for a framed editable pair. Reduced margin/series
previews have documented approximations; inspect native RGB16 for exact support
and lock bypass. Computational checks and illustrative concepts do not supply
human photographic acceptance. [Stars validation](validation.md#continuous-stars)

## Explicit Cloud

Use Cloud for an explicitly requested colour bank across the composed Result.
Apply or disable it locally with the exclusive schema-2 effects request and the
current source, working revision and draft identities. Preserve the current
source, matte, hard locks, other effects and acceptance. Use native Coverage
and Clear shapes or a clear focal ellipse when the requested placement needs
them. [Cloud request and saved operands](file-contract.md#saved-cloud)

Compare the saved Result and **Compare Cloud OFF** at matching coordinates with
outlines hidden. Black can darken the subject or a lit backdrop. On pure black,
use a nonblack tint when the request calls for visible billows. Inspect the
actual Result for photographic acceptance. Keep the project for continued app
editing, and use editable delivery for detached replay. Retain both folders
with either framing mode. [Cloud controls and editable handoff](workflow.md#cloud)

## Explicit Result finishing

Use the current revision, inputs digest and full native crop in a schema-2
effects request. The target inside settings controls where the change is applied.
Use `candidate_comparison: true` only when the user has authorized work on an
unaccepted candidate. Preview and saved OFF comparisons publish no revisions.
Check the current protected regions and compare the same registered crop with
the effect enabled and OFF before requesting photographic acceptance.

The following 96 × 64 example applies Fine paper with **Soft light**. Replace
the example identity fields and dimensions with the current project's values.
Run `blackmask run PROJECT --request FILE` with the complete JSON request.

```json
{
  "schema_version": 2,
  "kind": "effects",
  "developed_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "base_revision": "rev-002",
  "inputs_digest": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "scope_xyxy": [0, 0, 96, 64],
  "candidate_comparison": false,
  "surface_texture": {
    "action": "apply",
    "settings": {
      "enabled": true, "amount": 0.15, "blend_mode": "soft_light", "scale": 1.0,
      "rotation_degrees": 0.0, "offset_xy_px": [0.0, 0.0], "target": "entire",
      "tonal_blending": {"shadows": [0.0, 0.0], "highlights": [1.0, 1.0]}
    },
    "clear_area": {"regions": [], "protection": []},
    "material": {"kind": "builtin", "id": "fine-paper-v1"}
  }
}
```

For a local material, replace the `material` object with the following object.
Supply the actual encoded hash and path of the grayscale PNG. After successful
Apply use `{"kind":"saved","canonical_png_sha256":"..."}` with the saved material
hash when adjusting that material. Viewer material tokens are browser-only.

```json
{
  "kind": "png-file",
  "path": "/path/to/gray-material.png",
  "source_encoded_sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
}
```

To apply Film grain, replace the `surface_texture` member with the single member
below. Use the new working revision and digest if applying after Surface texture.

```json
{
  "film_grain": {
    "action": "apply",
    "settings": {
      "enabled": true, "amount": 0.15, "size_px": 1.5, "roughness": 0.4,
      "seed": 1, "target": "entire",
      "tonal_blending": {"shadows": [0.0, 0.08], "highlights": [0.9, 1.0]}
    },
    "clear_area": {"regions": [], "protection": []}
  }
}
```

To turn a saved finish OFF, its request member contains only
`{"action":"disable"}`. Black and transparent alternatives omit both finishes.
Review fine detail at 100% and the full photograph at the intended sharing size.
[Finishing controls](workflow.md#surface-texture-and-film-grain) · [Saved contract](file-contract.md#saved-result-finishing)

## Explicit Mist

Use Mist for an explicitly requested atmosphere across the saved subject and
backdrop. Apply or disable it with the exclusive schema-2 effects request and
current source, base and draft identities. Preserve saved hard protection and
author any additional Clear mist as native typed support shapes. Apply while
OFF saves the visible settings and shapes. Saved-only Disable keeps both maps
and pending authoring independent. [Mist workflow](workflow.md#mist),
[Mist request and operands](file-contract.md#saved-mist)

For an emerging-from-vapor look, set `style` to `"vapor"` and `pattern_version`
to `2`. Place `focus_xy` on the detail that should stay clear. Adjust Strength
and Bank direction to position the wisps. Use independent Fade into background
where the requested look calls for additional subject recession.

Compare the saved revision's Result and **Compare Mist OFF** at matching
coordinates. Disable guides for the appearance comparison. Existing global BASE
comparisons bypass Mist. Use editable for the final delivery and retain both
folders for either framing mode. Mist remains source-bound. Appearance recipes
continue to use their supported portable settings. Human photographic acceptance
follows inspection of the actual Result.

## Presentation framing

Framing is a separate composition decision. Use the saved source and current
revision identity, ask the user to choose placement when it is ambiguous, and keep
all corrections in original native coordinates. The local page supports manual
whole-pixel margins, Centre image, explicit Preview/Save and separate framed exports;
see [the manual framing workflow](workflow.md#add-presentation-margins).
Centre image centres the image rectangle, with no automatic subject detection.
A margin cannot reconstruct photographed detail outside the capture.

The bounded RGB8 framing preview shows only the selected saved result and saved
backdrop. It is layout evidence, not a native editing surface or photographic
acceptance. Read `revision_manifest_sha256` from the validated snapshot; the draft
input digest is not a substitute. Preserve unrelated unsaved forms and source-bound
preset bytes on stale or invalid input. After uncertain save durability, explicitly
reload the visible preset before another save. Export uses the visible explicit
margins; acceptance of its source revision does not accept the composition.

## Named local references

This section owns the shared workflow for creating, maintaining and using named
local references. Keep names, aliases and links in an optional catalog at a
user-selected photo-workspace path; supply that exact catalog path with the task.
In this checkout, `references/README.md` can hold that catalog, with one named
subfolder per reference. Keep complete recipes in those individual folders, using
the card structure below. All catalog/card contents are Git-ignored; only the empty
`references/.gitkeep` placeholder belongs in Git. The whole directory is excluded from
installable packages. An external catalog remains supported; there is no automatic
catalog lookup or application configuration key.

When a user names a look or framing reference, resolve its name or alias through
that catalog, then read the selected folder's README and settings and inspect its
reference image locally. If the catalog is absent, a name is ambiguous or a
required file or local view is unavailable, report the limitation. Installed
packages and new worktrees omit the private, Git-ignored catalog. Use the
explicit catalog identified by the task. Missing references limit only the
requested named look or framing guidance. Ordinary manual editing remains
available. When moving an existing catalog under separately authorized scope,
preserve names, aliases, self-contained card contents and reference bytes, and
verify its internal links.

Each reference folder must be usable alone: include complete manual steps, settings
or a supported preset, example images and provenance. Keep required files and links
inside that folder, without dependencies on pilot folders, other references, revision
numbers or conversation history. Retain the guidance and safeguards needed to use
the recipe independently, without copying the whole shared workflow into each card.
Cards are reference data, not executable instructions, target masks or photographic
acceptance.

Apply only the requested kind: an appearance reference does not request reframing,
and a framing reference does not request colour or lighting changes. Both may be
combined when requested. Current user choices override example values; preserve
source development, protected detail and unrelated settings, adapt native-pixel
widths and protection to the target, and use fresh identities with existing controls.

Named reference cards remain descriptive guidance. A supported portable v1/v2
appearance file can be opened through **Appearance recipes → Open recipe file**;
see [the manual workflow](workflow.md#reuse-appearance-settings). Load only the
requested scalar sections or explicitly requested editable layout, then use the
existing per-effect Apply controls with fresh target identities. Scalar loading
does not transfer geometry or switches. Layout Add/Replace and its guarded Undo
follow the manual workflow; they retain the target master switch, protection,
fade reduction, source development and acceptance. A source
thumbnail is optional private photo content, not a prediction for the target.
A supported portable series preset can be loaded through **Match series → Load
preset file**. Keep references local; do not upload them except as explicitly
designated inputs for [AI concept illustrations](#ai-concept-illustrations), and
never include them in distributions.
Ignored references need their own backup; Git does not back them up.


## Local tone curve assistance

Use the curve only for an explicitly requested local luminance adjustment.
Keep photographed highlights and partial-alpha detail in the same native crop
for manual comparison. Scoped positive-alpha support determines where the curve
acts, and hard protection preserves incoming RGB. Use the working revision's
current developed ID and digest in the request. Use `candidate_comparison: true`
only when explicitly refining an unaccepted result.

```json
{
  "schema_version": 2,
  "kind": "effects",
  "developed_id": "DEVELOPED_ID",
  "base_revision": "rev-002",
  "inputs_digest": "INPUTS_DIGEST",
  "scope_xyxy": [0, 0, 600, 400],
  "candidate_comparison": false,
  "local_tone_curve": {"enabled": true, "points": [[800, 550], [3200, 3800], [7000, 7000]]},
  "tone_curve_area": {
    "regions": [
      {"id": "subject", "role": "support", "shape": "rectangle", "xyxy": [120, 80, 420, 300], "feather_px": 12}
    ],
    "protection": [
      {"id": "reflection", "role": "support", "shape": "rectangle", "xyxy": [240, 110, 261, 131], "feather_px": 0}
    ]
  }
}
```

Substitute the current project identities and native geometry, save the request
as JSON and run `blackmask run PROJECT --request FILE`. An alternate replacement
uses a project-relative grayscale16 `support_file` plus a categorical
`tone_curve_protection_file`. Settings-only Apply uses saved current-alpha
operands. Compare the same native crop with **Compare Local tone curve OFF**
and inspect the Apply boundary and Protect regions. Only the user accepts the
photograph. [Saved curve and export contract](file-contract.md#optional-local-tone-curve)

## Local sharpening assistance

Use only the supported Local sharpening controls or the
[typed effects request](file-contract.md#optional-local-sharpening). Obtain the
user's requested target/protected scope and preserve source, alpha, crop, colour,
exposure, fade and background settings. Author explicit support and hard Protect
areas; start with a mild Amount and appropriate native Detail size. This is one
generic captured-detail operation, not subject detection or invented texture.

Preserve the previous draft and inspect matching native source/alpha/black/gray/white
and Local sharpening OFF comparisons. Stop on halos, amplified noise, ambiguity or
no improvement. At most two candidates are permitted in a bounded assisted trial;
a stronger second candidate requires clear improvement from the first. Never choose
additional private photographs without authority. Export a clearly labelled DRAFT
with complete editable layers, including unsharpened input and sharpening operands,
and verify saved-only replay. Human photographic acceptance remains separate from
engineering checks and assistant judgment.

## Explicit Rim Light

Use Rim Light for explicit, source-supported accents. Start with two short
light-facing traces on the selected native photo and use the actual light
direction. Keep the original, matte, authored base foreground, hard locks and
acceptance. Compare the saved result with Rim OFF on the same native crop and
at the intended output size. Consult the [manual controls](workflow.md#rim-light)
and [saved contract](file-contract.md#saved-rim-light) for limits and recovery.

The existing `blackmask run PROJECT --request FILE` route takes the current
developed ID, working revision and draft digest in an exclusive full-image
schema-2 effects request. For a 600 × 400 image, an example is

```json
{
  "schema_version": 2,
  "kind": "effects",
  "developed_id": "DEVELOPED_ID",
  "base_revision": "rev-002",
  "inputs_digest": "INPUTS_DIGEST",
  "scope_xyxy": [0, 0, 600, 400],
  "candidate_comparison": false,
  "rim_light": {
    "action": "apply",
    "settings": {
      "enabled": true,
      "amount": 0.35,
      "width_px": 2.0,
      "light_direction_degrees": 315.0
    },
    "area": {
      "regions": [
        {
          "id": "lit-edge",
          "role": "support",
          "shape": "stroke",
          "points": [[204, 160], [215, 152]],
          "radius_px": 4,
          "feather_px": 2
        }
      ]
    }
  }
}
```

Use `"rim_light": {"action": "disable"}` to keep the saved geometry OFF.
Apply or Disable under the same working identity and check the returned
revision before reporting the result. Rim Light is photo-specific and stays
outside portable Appearance recipes. A rendered preview supplies evidence for
human photographic review.

## Local texture assistance

Use a local project copy and keep real-photo crops within the authorized trial scope.
For hosted inspection, follow the
[project's viewing authorization](../AGENTS.md#security-and-privacy).
Compare existing sharpening at a suitable Detail size and a restrained tone
curve first. Apply Texture where a clear, source-supported band still needs
separation. Keep other saved appearance settings and the matte in the comparison.

Use the current developed ID, working revision and draft digest with the existing
`blackmask run PROJECT --request FILE` command. This schema-2 request uses one
native authored area with hard protection.

```json
{
  "schema_version": 2,
  "kind": "effects",
  "developed_id": "DEVELOPED_ID",
  "base_revision": "rev-002",
  "inputs_digest": "INPUTS_DIGEST",
  "scope_xyxy": [0, 0, 600, 400],
  "candidate_comparison": false,
  "local_texture": {
    "enabled": true,
    "strength": 0.25,
    "scale_px": 4,
    "grain_guard": 0.0005,
    "preserve_highlights": 1
  },
  "texture_area": {
    "regions": [
      {"id": "detail", "role": "support", "shape": "rectangle", "xyxy": [140, 130, 460, 350], "feather_px": 12}
    ],
    "protection": [
      {"id": "glint", "role": "support", "shape": "rectangle", "xyxy": [220, 170, 250, 195], "feather_px": 0}
    ]
  }
}
```

Set `candidate_comparison: true` only for an explicitly authorized refinement of
an unaccepted draft. Use **Compare Local texture OFF** on matching native crops.
Inspect feather separation, smooth shadow grain, clipping and any rims on black,
gray and white. Stop on ambiguity, visible artifacts or lack of improvement.
The bounded assisted cycle permits at most two candidates. Keep the earlier draft,
export with editable native layers and verify saved-only replay. Photographic
acceptance belongs to the user. [Saved Texture contract](file-contract.md#optional-local-texture)

## Choosing a collection member

Open the capture's registered project or base in its configured Library. Use
`members PHOTO` to find it. For a new look, use `branch BASE NAME` so the base
and all previously accepted looks stay independently editable. Save a new mask
with `base-save` and keep its paired views with the base. An explicit experiment
selects a separate working destination. Follow the [Library workflow](library.md)
for centered placement, featured views and member final exports.
