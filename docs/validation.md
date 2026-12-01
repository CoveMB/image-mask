# Verification

## Rim Light

The [Rim Light file contract](file-contract.md#saved-rim-light) specifies the
native geometry, bounds, saved roles and delivery versions. The automated
checks use synthetic inputs:

- [Geometry and RGB16](../tests/test_rim_light.py) compare full-native reference
  results with bounded tiles, including cropped borders, true holes, thin
  structures and overlapping strokes. Resource and cancellation checks exercise
  admission. The RGB test verifies exact bypass, common gain and single-alpha
  composition.
- [Saved revisions](../tests/test_rim_light_project.py) exercise frozen roles,
  prepared inheritance, stale alpha and lock changes, strict ingress, repeat
  Apply and recovery. [Viewer checks](../tests/test_rim_light_viewer.py) verify
  saved diagnostics, exact lock capture and provisional edge comparisons.
- [Delivery checks](../tests/test_rim_light_delivery.py) cover detached replay,
  effect order, mixed Stars, v12 native and framed output, and cache rejection
  of substituted pre-Rim pixels.
- The isolated [Chrome lane](#reusable-isolated-browser-setup) uses the existing
  installed Chrome and locked Playwright packages. The Rim journey covers
  keyboard and cropped pointer tracing, candidate permission, Compare OFF,
  Apply, history and reopening.

On November 30, 2026, the native default suite reported 3,424 passed, 11 skipped
and one failure. The same installed runtime reproduced that failure on pinned
main `4e9a660`. The existing Stars relief reference exceeds its `1e-15` tolerance
by reaching an absolute difference of `1.11022302e-15` in one projected value.
Its native and cropped RGB16 assertions passed. Twelve additional Rim integrity
cases and all five journeys in the separate Chrome lane passed. Repository-wide
Ruff lint, formatting and mypy passed. Independent review and scoped follow-up
resolved the bounded request, replay and donor regression findings. A pinned
prior reader opened its earlier revision and rejected a saved schema-5 Rim revision.

Photographic calibration requires a selected native photograph. Compare Rim
OFF with two short light-facing strokes in the same native crop and at the
intended output size. Check the dark silhouette, thin antennae, saturated
petal tips, the opposite edge and opaque subject-on-subject boundaries.
Engineering checks leave photographic acceptance with the photographer.

## Result finishing

The finishing tests exercise independent RGB16 scalar references, material import
and canonicalization, tonal endpoints, partial coverage, Clear and hard-lock
projection, saved OFF, restore/recovery, bounded viewer requests, and detached
editable replay for native, Add margins and Match series. The combined scene
fixture applies Background pattern, Mist, Surface texture and Film grain through
the same saved project. Diagnostic export variants are compared byte for byte.

The in-app browser exercised a synthetic grayscale import, keyboard Preview,
Clear rectangle and overlay, Apply, saved OFF comparisons, sibling draft rebind,
explicit candidate Apply and reload. Its editable draft export included Black
and transparent variants, and detached replay matched its Result TIFF exactly.
The installed-Chrome runner now includes the same journey with an application
restart. Its isolated Playwright packages were unavailable in this environment.

On the macOS development host, synthetic 4096 × 3072 and 8000 × 5000 images used
both effects, an empty authored Clear area and a small saved RGB lock. These
are whole-process peak RSS measurements, with the incremental peak measured
after allocating the in-memory source and the saved maps. Estimated bytes cover
finishing buffers and exclude the incoming Result and other upstream buffers.
Crops were 1024 × 768, Add margins previews used a 1024-pixel long edge, and
Match series used 640 × 800 output. Source decoding and TIFF/PNG output writing
were outside this measurement.

| Path | 12.6 MP, seconds | 12.6 MP, incremental MiB | 40 MP, seconds | 40 MP, incremental MiB |
| --- | ---: | ---: | ---: | ---: |
| Native render | 4.31 | 262 | 13.46 | 604 |
| Native crop | 0.32 | 115 | 0.26 | 107 |
| Add margins preview | 0.53 | 193 | 0.74 | 362 |
| Match series rendering | 0.54 | 124 | 1.46 | 126 |

The 40 MP six-panel revision overview, including its JPEG write, took 17.39
seconds and reached 1.88 GiB whole-process peak RSS. Its scoped diagnostic
regression checks strip size and exact diagnostic RGB8 samples.

The grain reduction probe compared method output to independently averaged
native blocks for four sizes and three phases at each of 2:1, 4:1 and 8:1.
The absolute mean field residual stayed below 0.005 for the tested cases.
Energy depends on size and phase. At 8:1, size 1.5 reduced to zero while the
native block-averaged RMS was 0.079. At 8:1 and size 8, the reduced RMS was
0.221–0.299 versus 0.221–0.248 in the reference. Use the native crop to assess
fine grain. Grain reduction is an approximation and its reported measurements
are evidence for these settings only.

## Continuous Stars

This scope covers varied automatic stars, placed points, individual size and
warmth, independent Lift/Shade surface relief and optional Near/Far accents. See the separate
[Rim Light](#rim-light) and [Local texture](#local-texture) checks.
The [Stars file contract](file-contract.md#saved-stars)
defines the analytical equations, stable catalog, coordinate conventions,
closed saved formats, exact replay with the recorded runtime and transformed
approximations. The [manual workflow](workflow.md#stars) defines controls and
recovery.

### Deterministic coverage

- [Particle tests](../tests/test_stars.py) check stable prefixes/salts, compact
  analytic integrals, tiny footprints, correlated far-alpha occlusion,
  categorical lock unions and metadata-only memory/work admission.
  [Relief tests](../tests/test_stars_relief.py) check independent linear-RGB
  gain references, exact cancellation, equivalent oval geometry, alpha/lock
  bypass and projected native-cell averages.
- [Subject-aware Stars tests](../tests/test_subject_stars.py) check tip and
  notch placement, continuous partial coverage, off-crop halos, integrated
  energy, clear-background RGB16 equality and admission across output paths.
  [Historical editable fixtures](../tests/fixtures/stars-v1.json) preserve
  standalone v11 and mixed Rim Light v12 projects, notes and pixel witnesses
  captured before the new renderer. The [v2 fixture](../tests/fixtures/stars-v2.json)
  pins decoded native and translated RGB16 before authored edits. The
  [named-member test](../tests/test_member_presentations.py)
  also checks the historical frozen receipt and new saved-placement delivery.
- [Saved-project tests](../tests/test_stars_project.py) cover canonical settings
  and TOML null adapters, OFF bindings, prepared null alpha, cycle-safe parent
  witnesses, changed-guide protection pixels, stale/replaced retained requests,
  namespace aliases, cold/warm validation, bounded large generic classification
  and geometry-aware decoder admission. Pointer tables in very tall Pillow
  images are counted separately from pixel bytes; large-pair admission tests
  use metadata rather than allocating the rejected images. Categorical PNG
  reads use a bounded pixel-only view that checks original chunk CRCs without
  passing ancillary metadata to Pillow. Coverage includes interlaced and
  non-interlaced scalar bit depths and fragmented image data.
- [Lifecycle tests](../tests/test_stars_lifecycle.py) exercise actual operation
  routing, saved A/pending B through prepare/matte/repair/restore, receipt races,
  strict CLI/HTTP ingress, rejection before native decoding, recoverable
  publication failures and aggregate comparison work. Matting in these fixtures
  is stubbed; this is application-state evidence, not inference quality.
- The varied field tests exercise stable Count prefixes, seeded size variation
  and rays, separated glows at Depth zero, narrow subject support and
  hard-protected centres. Authored point tests exercise strict edit round trips,
  exact donor pixels outside a point's support, deletion, stale padding,
  a working matte that no longer fits its saved placement, projected filter
  locks and native-companion admission before publication. Viewer tests cover
  explicit pointer roles, keyboard cancellation and draft recovery after
  reloading during Apply. Framing previews share one validated developed TIFF
  per request.
- [Native rendering tests](../tests/test_stars_rendering.py) cover Result-only
  composition, frozen pre-relief fade, unchanged saved foreground/alpha/locks,
  diagnostic bypass, gallery/review/export and owned relief-only panels.
  [Transform tests](../tests/test_stars_transforms.py) cover magnification,
  fractional borders, full optical/filter lock support, grouped RGB sampling,
  extra live iterator memory, reduced margins and native alignment.
- [Viewer checks](../tests/test_stars_viewer.py) and
  [delivery checks](../tests/test_stars_delivery.py) extend these contracts
  through saved-state controls, detached editable replay, normal export reuse
  and cache inspect/clear.
  A valid result hash by itself is not an independent expected Result: replay
  starts from the delivered pre-relief foreground and authoritative operands.
- Per-star coverage measures a halved foreground glow at a fixed centre and
  checks exact native RGB16 for its siblings, crop and reset. Independent
  linear-RGB references cover two overlapping tints on neutral and coloured
  inputs, partial alpha and hard locks. Other cases exercise sparse request
  and recipe round trips, stale or swapped anchors, budgeted dense selection,
  Count dormancy, new patterns, detached finishing replay and saved OFF.

The per-star Chrome journey locates a synthetic foreground glow in the served
thumbnail of a translated, letterboxed placement. Pointer and keyboard find
the same target. The journey exercises Size and Warmth with the keyboard,
ignores a late lookup reply after the coordinates change, and checks saved values
after reload. Native RGB16 outside the edited footprint matches the donor.
Reset matches the complete donor Result. All eight installed Chrome journeys
passed with Chrome 158.0.8127.37 and Playwright 1.64.1.

The prior viewer at `ed104337` opened an untouched pre-feature project copy.
It rejected the copy with Stars record schema 3, including after restoring
the working pointer to a pre-feature revision while latest Result referenced
the extended revision. These checks used synthetic projects.

The native default selection covered all 3,760 cases in a serial prefix and
four disjoint batches. The combined result was 3,745 passed, 14 skipped and one
failure. The five standalone storage cases passed when run with their own
macOS sandbox after the shell's nested sandbox was rejected. The projected
relief test reproduced its existing `1.11022302e-15` difference against a
`1e-15` tolerance on `ed104337`. Its native and cropped RGB16 checks passed.
Repository-wide Ruff lint, formatting and mypy passed.

### Recorded automated run

The complete repository run on production implementation `6e70bf1` collected
3,339 tests and reported **3,315 passed, 10 skipped and 14 failed** in about
59 minutes. It used the explicitly enabled Linux adapter described below;
no tests were excluded. All dedicated `test_stars_*` groups passed. The skips
were four real-browser journeys and six live-model/photo checks with unavailable
prerequisites. These skips leave the applicable native evidence gates open.

Six failures came from three legacy test functions whose fixtures no longer
matched the implemented contracts. The CLI routing double lacked the new
optional classified-request argument. Two mutation tests expected a later stale
error although the required prepare-parent binding rejected the change first.
The corrections in `725f1b8` preserve the narrow CLI double, explicitly distinguish
ancestor and sibling lock donors, require exact rejection reasons and verify
unchanged state and published revision names. All **16 focused cases passed**,
including every corrected variant and the real Stars CLI byte-binding check.
These corrections change only local test functions; production and shared
fixtures are unchanged.

Seven failures reproduced on the unchanged baseline under the same adapter:

- One CLI diagnostic requires a native ARM64 Python 3.12 environment, which
  this Linux x86-64 interpreter does not provide.
- Three lock-observation cases inject or intercept Darwin `fcntl` calls. The
  Linux adapter observes `/proc/locks`, so it does not reach those injections.
- Three browser-runner contract cases require macOS's `/private/tmp` layout,
  which is absent here. They fail before the mocked browser launch.

The remaining failure was a three-second client socket timeout while the
existing HTTP manual journey polled its second Prepare. Fresh runs passed on
both feature and baseline. An independent replay of the two preceding
lock-observation cases, all five intervening tests and the journey also passed
the journey on both branches; only the known Darwin-interception cases failed.
The original timeout remains unexplained. These reruns establish neither its
cause nor a baseline reproduction, and no timeout or assertion was relaxed.
If it recurs, capture server thread stacks and stage timings before changing
the implementation. This remains a verification risk for native validation.

After the test corrections, repository-wide Ruff and formatting checks passed
for 112 Python files, and mypy passed for all 41 source files. Independent task,
whole-branch and scoped fix reviews closed all actionable implementation
findings. The complete suite was not repeated after the isolated test and
documentation corrections; its production source is unchanged. These results
do not establish a green supported-native suite or photographic acceptance.

### Execution environment and limits of the evidence

Development verification used Python 3.12 on Linux with the repository's pinned
numerical/image dependencies. Pure math tests ran directly. Tests involving
the existing macOS filesystem boundaries used a temporary, explicitly enabled
adapter: Linux `renameat2(RENAME_NOREPLACE)` for exclusive publication and
read-only `/proc/locks` observation for writer status. A separate isolated test
interpreter retained the same adapter in child processes that replace
`PYTHONPATH`. Production guards, supported platforms, dependencies and native
browser isolation were not changed. These runs exercise synthetic application
logic and kernel-backed Linux substitutes; they do not establish Darwin
publication/durability or lock-observation behavior.

Allocation figures must retain their provenance. Python-tracked scratch probes
exclude native codec storage; small process RSS probes are not camera-resolution
peak measurements. Resource tests use conservative geometry-aware estimates and
instrument actual bounded tiles/iterators. Rejection of an estimated giant
mask pair is a preflight result, not an allocation benchmark of that pair.

The supported `tests/run_browser.py` lane uses macOS `sandbox-exec` and the
documented installed browser packages. The synthetic Stars journeys exercise
pointer and numeric placement, a non-square preview content box, window
letterboxing, candidate gating, pending edits during Apply, reroll and editable
export. Pointer mapping uses viewport coordinates and the actual image content
rectangle. The coordinate fields provide independent keyboard input.
[CSSOM View](https://www.w3.org/TR/cssom-view/) ·
[W3C pointer alternatives](https://www.w3.org/WAI/WCAG22/Understanding/dragging-movements)

### Native photographic calibration still required

For a first automatic pattern, compare matching effects-off and Stars renders
at Counts 128 and 192, Amount 0.35 and Depth zero. Inspect both the ordinary
native RGB8 overview and the saved placement at its normal preview size.
Look for separated luminous cores, wider halos and readable petal texture.
Check a clear sky patch and a crossing halo near the silhouette. Full-resolution
flux and synthetic fixtures provide engineering evidence. The photographer
decides whether the appearance suits the real photo.

On an authorized native project, preserve source and acceptance. Keep **Stars
ON** for the paired comparisons on identical native crops. For F-only, use a
positive **Number of stars** and **Amount (%)**, with **Surface relief** OFF
and **Particle depth (%)** at zero.
For relief-only, enable **Surface relief** with a configured oval and positive
EV, and set **Amount (%)** to zero to mute automatic and placed stars. Compare
both with the combined base particles and relief. Separately compare Near, Far and Both
at a fixed seed, Count and positive depth amount, then sparse, intermediate and
fine counts at the intended output scale. Inspect focal insect detail, glints,
grain, flattened folds, oval transitions, weak chance occlusion and disappearing
dust. Keep hard locks explicit. A neutral or adverse result can stay OFF. Use
the native photo to assess anatomy and native preservation.

Use the existing [Local exposure](workflow.md#local-exposure) and
[Local texture](#local-texture) checks for their separate tonal/detail questions.
The separate [Rim Light](#rim-light) check exercises upstream foreground
selection. Computational correctness, browser usability and human
photographic acceptance remain separate decisions.

## Refine edge

### Stronger preview

On the 468 × 263 procedural bee, Standard and Stronger used the same three
brush areas and the installed ViTMatte Base CPU model. Paired 1:1 inspections on
black, gray, white and alpha showed clearer facial bristle gaps and more defined
crown wisps. The difference was strongest on white and alpha, visible on black,
and faint on gray. Mean displayed alpha in known empty gaps fell from 0.031 to
0.012 on the face (320 samples) and from 0.035 to 0.015 on the crown (389 samples).
Of 926 sampled partial-tip pixels, 24 crossed above alpha 0.10 and none crossed
below it. The central defocused upper back matched at 1,710 of 1,711 sampled
alpha8 values. The remaining value differed by one level. Inspection found no
new brush seam. The square from an intentionally placed saved lock was visible
in both modes. Full-frame inspection at native size and at 50% found a subtle
change around the face and crown. On gray it was barely visible at 50%.

A separate Stronger preview on the same fixture cleared a marked gap and kept
the exact partial working alpha at a protected tip. Apply reproduced the
reviewed alpha and support. Model-free replay matched every saved alpha16 sample,
including 113,056 zero-support samples and all 36 samples under the saved lock.
The foreground RGB16 TIFF was byte-identical to the parent. An existing
feathered draft without mode metadata also replayed exactly. The in-app browser
exercised keyboard rectangle guides, Undo, editing the same selection between
modes, all four preview views and keyboard Apply. The photographs themselves
still need individual review. [Edge regression tests](../tests/test_edge_refinement.py)

### Inward feather

A 468 × 263 procedural bee used an overfilled starting matte and the installed
ViTMatte Base CPU model. Hard and feathered weights were applied to the same
quantized candidates and compared on matched native Alpha, Black, Gray and
White crops. The three-pixel feather reduced the peak repair-induced alpha
step at the perimeter by about 93% in the face, abdomen, crown and upper-back
crops. The crown retained visible wisps and open gaps. The defocused upper back
showed a soft band when the brush ended mid-transition. A wider brush spanning
the falloff gave a gradual edge with no visible brush arc in this fixture.
Increasing the feather alone to 10 pixels on the tight mark removed all
full-strength samples from the upper-back crop.

The wider-mark run verified identical preview and saved support16, identical
preview, saved and replayed alpha16, 114,335 exact outside-footprint alpha
samples, 6,625 exact full-strength candidate samples, and the same foreground
RGB16 TIFF bytes. Regression tests also cover round ends, brush sides, overlaps,
clipped and narrow marks, partial-alpha locks, changed confirmed cores, and
hard-edge replay. [Edge regression tests](../tests/test_edge_refinement.py)

Photographic acceptance requires inspection of the actual photograph.

### Original hard-edge validation

The earlier matched synthetic comparison used one 160 × 112 RGB16 source, the installed
ViTMatte Base CPU model, identical confirmed cores, a defective starting matte,
and a saved lock on a defocused section. Manual prepared-support repair and
**Refine edge** produced identical alpha16. Both left alpha outside the marked
area and under the blur lock sample-exact. In 1,835 known-empty gap samples, mean
alpha went from 0.126 in the starting matte to 0.010 after repair. All 45 marked
tip samples reached alpha 0.10 or higher. The same native crop was inspected on
Source, Alpha, black, gray, and white. This fixture establishes parity and bounded
repair behaviour. It does not establish photographic acceptance or hands-on time
savings on real photographs.

The headless Chrome 158 check used the installed model and a synthetic project
with non-loopback page requests blocked. It exercised native pointer endpoints
in a cropped Source view, numeric rectangle entry, Undo, exact coverage overlay,
Before/Preview at 1:1, and keyboard Apply. Automated viewer checks protect
transient preview isolation, cross-tab result binding, acceptance and draft export
guards, exact preview-to-Apply alpha and RGB locks, stale Color cleanup,
interrupted publication, restore, and model-free replay.

## Local texture

Synthetic tests cover spatial scale, weak band and highlight guards, step halos,
clipping, exact protected RGB16 and A16, and repair with captured partial-alpha
RGB locks. HTTP and keyboard tests exercise the typed request, native OFF crop
and stale-alpha recovery controls. Native, Add margins and Match series editable
deliveries replay from their saved operands and reject a changed Texture input
on export reuse. These checks exercise engineering behavior. Native photographic
acceptance requires the user's own crop comparison.
[Filter](../tests/test_texture.py) · [Project](../tests/test_texture_project.py) ·
[Viewer](../tests/test_texture_viewer.py) · [Delivery](../tests/test_texture_delivery.py)

All 402 tests in the scoped Local exposure and Local texture supplemental run
passed using a Linux adapter confined to pytest temporary directories. The
engineering checks and photographic calibration on supported macOS remain pending.
The execution record is available in the source checkout at
`docs/superpowers/reviews/2026-11-29-local-detail-execution.md`.

## Local tone curve

The synthetic kernel and saved-project tests cover the RGB16 reference values,
gamut limiting before feathering, strict settings, exact protected partial
samples, and the original pre-Exposure clipping count. They exercise prepare,
matte, repair, stale BASE review, Disable, rebuilt alpha and earlier accepted
export. Failed writes and changed inputs preserve the revision pointers.
Acceptance and export diagnostics name the effects that need a rebuild or
explicit disable, including cleanup and the tone curve.
[Kernel and lifecycle tests](../tests/test_tone_curve.py)

The delivery tests replay selected and composed RGB16 from the native operands
after removing access to the project and capture. They cover an enabled and
disabled curve, native and both presentation modes, and Shadow fade without
an Exposure record. A separate retry of the pre-curve v5 native, add-margins
and companion folders from `0bf8ed5` reused all three original paths and all 31
member hashes, including manifests and README files.
[Delivery tests](../tests/test_tone_curve_delivery.py)

Chrome 158.0.8127.36 on macOS ran the shipped loopback page against a synthetic
64×64 RGB16 project. The isolated Playwright target was unavailable. The
installed Chrome was driven through DevTools with a dedicated macOS sandbox
that allowed writes only to the test folder and outbound network only on
loopback. Native controls confirmed that external connections and writes
outside the test folder were denied. Keyboard entry and Apply preserved
focus, Compare OFF loaded the corresponding native crop without publishing
a revision, and a new viewer server and browser profile reopened the saved
points and shapes. A browser-initiated native editable Draft export replayed
selected and composed RGB16 exactly. The protected partial-alpha sample kept
its RGB16 and the complete alpha16 matched. The browser displayed RGB8.
This synthetic run supplied no private-photo or photographic acceptance evidence.

The documented schema-2 example ran through the installed `blackmask run`
command after providing synthetic project identities. Its adjusted and
protected RGB16 and alpha16 were checked against the fixture and the documented
controls and links were checked against the shipped page and maintained files.
[Request example](assistant-workflow.md#local-tone-curve-assistance) ·
[HTTP and keyboard tests](../tests/test_tone_curve_viewer.py)

An independent read-only review checked the five planned risks across the
kernel, saved locks, clipping diagnostics, v5 replay and viewer draft
ownership. It reported no material findings.

## Photo lifecycle acceptance coverage

`test_library_storage_journey.py` remains the single combined deterministic
storage journey. It uses a small asymmetric RGB16 image and sidecar, the real
filesystem and shipped `ReviewServer` in fresh Python processes. Only inference
is substituted. HTTP interaction is **not real-browser coverage**.

| Original stage | Implemented assertion / retained owner |
| --- | --- |
| 1. Import | Exact source/sidecar bytes and modes, one library owner, explicit configuration, source/master preservation; `test_library.py` retains import identity/alias boundaries. |
| 2. Edit and accept | Guidance, partial-alpha lock, successive matte/shading revisions; working rev-004, accepted rev-005, latest rev-006; preserved accepted bytes and Draft gallery. `test_effects.py::test_both_effects_repair_independent_stale_rebuild_and_fresh_export` retains the combined cleanup/shading repair/rebuild case. |
| 3. Reopen | Stop the actual server process, launch a fresh interpreter, compare revision/guidance identities, acceptance, saved framing/series settings and editable assets. |
| 4. Deliver | Native TIFF16/PNG8, framed and series results, complete editable companion membership, ICC profiles, dimensions, manifest bindings, and independently evaluated compositing. Default accepted export and explicit latest Draft export differ. |
| 5. Reconstruct | A fresh process renders all three modes with no prior export/cache; reuse is forbidden. Python read allowlisting and negative controls block original/project/export/model reads. On macOS, the installed sandbox additionally denies native reads of those roots, tested with libc. Compare exact delivered bytes and decoded pixels to frozen references. |
| 6. Recover | Existing combined import/publication/gallery fault variants plus real import/process-death and export-pair tests in `test_library.py`, `test_resume.py`, `test_repair_operations.py` and `test_export.py`. Pre-publication rollback, visible post-publication uncertainty and valid native-only partial pair success retain their distinct contracts. |
| 7. Storage | Preserve original/accepted dependencies and diagnostics across cache clearing; inspect directories, symlinks and hard-link counts in the reconstruction copy. The scoped Python write guard includes a rejected outside-write control. Existing library/cache/export boundary tests retain collision, broken-reference and protected-alias checks. |

`storage_journey_process.py` is a test helper, not a second processing path or a
public test mode. Its Python audit guard is not an OS sandbox for native writes.
Non-macOS reconstruction runs report Python-only isolation explicitly. Tests do
not remove unknown data; interrupted stages and failure evidence remain test-owned.
On macOS, invoke pytest directly: reconstruction starts its own native sandbox.
Wrapping the whole suite in `sandbox-exec` fails because macOS rejects the nested
sandbox; rerun only that affected case without the outer wrapper.

Routine command with the repository's installed Python environment:

```sh
rtk proxy python -B -m pytest -q -p no:cacheprovider
```

`test_lifecycle_live.py` is the **mandatory I10 technical evidence variant**. It is
separate from optional B photographic smoke; a skipped prerequisite leaves I10
evidence open. The existing `test_models.py` / `test_matte.py` integration probes
use synthetic inputs and are reported as component evidence, not photographic smoke. Supply an
explicit local DNG fixture through `BLACKMASK_LIFECYCLE_RAW`, and already-installed
pinned assets through `BLACKMASK_SAM_CACHE` and `BLACKMASK_VITMATTE_CACHE`.
The variant copies the capture into isolated storage, runs actual RAW development,
CPU SAM (cold/warm) and native ViTMatte, kills a child after a verified tile is
published, resumes through the CLI, exercises a scoped repair with a partial-alpha
lock, and exports editable layers. Fresh CLI processes then author guidance,
repair, exercise stale shading rejection/rebuild, export, restore and author again.
A separate small synthetic acceptance fixture checks that actual model
interruption/resume preserves accepted revision, export and original bytes. Each model receives its own explicit MPS
success/error disposition. Timings, dimensions, tile metadata, peak RSS and logical
storage are saved in the test workspace. These observations are not performance
limits or calibrated photographic scores.

```sh
rtk proxy python -B -m pytest -q -p no:cacheprovider tests/test_lifecycle_live.py
```

For offline evidence, launch that command under an OS network-denial policy,
redirect HOME/cache/temp storage into the test workspace, and set
`BLACKMASK_LIFECYCLE_NETWORK_DENIED=1`. The test verifies a denied loopback connect;
offline environment flags alone do not prove isolation. No setup/download command
is called. All resulting photographic revisions stay Draft. The scoped repair is
a technical preservation exercise, not evidence of a genuine source-visible defect
or a successful assisted photographic correction.

`test_optional_fixed_photo_smoke` retains optional B separately. Select a fixed,
locally available oriented RGB photograph with `BLACKMASK_LIFECYCLE_SMOKE_PHOTO`
and the existing ViTMatte cache. It copies the fixture and runs one native centre
crop through actual CPU inference, retaining hashes, backend and diagnostics.
Missing configuration is an explicit skip; inference/validation errors fail.
This optional smoke does not satisfy mandatory I10 evidence.

Separate local evidence exercised one genuine source-visible petal defect through
an actual assisted cycle: exact preservation passed, but the native comparison
showed a new rectangular boundary. The cycle recorded regression and stopped after
one attempt. Subsequent fresh CLI manual-control continuation kept that cycle
closed and the photo Draft. This is not successful photographic correction.

A copied accepted spider project also rendered in a fresh process without access
to the real library or models. All sixteen delivered image/settings payloads matched
its historical export exactly; then-current v4 manifest/README changes were reconciled
against the older v3 contract. Native web/source crops were inspected, and all 214
real-library file hashes and modes stayed unchanged. Those are bounded replay and
agent-observation results, not new human acceptance. Missing flower/dragonfly
accepted-project assets and wing observations remain explicit gaps.

### Local-directory independence — 2026-10-28

A native ARM64 Python 3.12.14 environment was recreated from the existing
application lock using 41 locally available, hash-verified binary wheels, without
downloads or copying an installed environment. Its base interpreter is outside
the development retirement tree. A fresh source export omitted Git metadata,
ignored runtimes, private configuration, photographs and personal references;
the exported checkout had no `local/` directory.

Separate native-sandbox CLI probes exercised both an editable installation of
that export and a regular wheel installation from another working directory.
Both initialized an explicit library, imported a synthetic RGB16 TIFF and sidecar,
reopened/read project status and preserved the original/sidecar hashes. Python
and native C negative controls rejected original-checkout reads; a socket control
confirmed network denial. The wheel probe also denied the exported source tree.
Installed UI assets and the example configuration remained readable. This is
enforced read isolation for those probes, distinct from directory absence; it
does not establish isolation of every application path or of the full test suite.

Runner regressions first failed against the old implicit-path behavior, then
passed all ten cases, including paths with spaces, fresh default evidence,
incomplete selected packages, ambient package/Node rejection and the existing
owned-process-group timeout sequence. Browser processes are doubled in these
runner tests; they do not supply real-browser evidence. Ruff check/format and
Mypy passed on the settled source/tests. The first baseline test run encountered
five native `sandbox_apply: Operation not permitted` failures inside the tool
sandbox. The replacement full suite ran directly outside that outer sandbox,
since the storage journey creates its own native sandbox: **2,677 passed,
7 skipped**, exit 0 (1,684.99 seconds). The seven unselected browser/model/private
input lanes remain skips in that run; the separately selected checks below do
not close the private-photo/I10 recovery or photographic-acceptance gaps. An
earlier interrupted full run is incomplete evidence, not a pass.

The separately approved real-browser lane then installed only the three missing
locked browser wheels, reusing cached locked `typing_extensions`, into a fresh
separate package target. Chrome 156.0.8078.48 / Playwright 1.64.1 completed the
synthetic browser journey: **1 passed**, exit 0 (61.50 seconds). Its native network,
outside-write and browser external-network controls passed; profiles and evidence
were test-owned, and the exported checkout still had no `local/` directory.
The successful browser run did not exercise a real timeout or operator interruption.

One separately approved 64×64 synthetic RGB16 journey then ran the installed CLI's
real SAM preparation and ViTMatte matte processing on CPU, using existing explicit
hash-pinned model caches. It completed in 22.11 seconds under a 300-second
process-group cap, exit 0, without timeout. Source bytes were preserved, three SAM
candidates and one inferred matte tile were recorded, and acceptance remained unset.
The native policy denied networking and original-checkout reads. Observed child
`getrusage` maximum resident size was 1,926,250,496 bytes on macOS; this is an
observed process measure, not a general memory bound. OpenMP emitted temporary-file
size warnings in both CLI stages; both still exited 0. No model was downloaded.

Built distributions contain the packaged UI/configuration in the wheel and the
maintained documentation, locks and required test helpers in the sdist. Archive
member/metadata inspection found no private home paths, photo/reference trees,
Git metadata, `local/` or development planning material. No manifest change was
needed. Maintained setup, library, assistant and browser instructions now use
explicit independent paths; workflow, guidance, file-contract, troubleshooting
and package declarations were checked without requiring behavior/schema changes.
Their local link targets resolve. The historical series-framing cleanup note is
preserved, and its old raw-record paths are identified as retired.

Real-browser and real-model checks remain separate from synthetic/stub evidence.
Missing SAM assets fail with `Pinned SAM assets missing; run explicit setup-model`
without downloading them. That verification changed no private photograph, accepted
state, personal catalog, launcher or real storage configuration. It grants no
photographic acceptance or general release-readiness claim.

The approved development cleanup removed `local/evaluations/`, `local/plans/`,
`local/examples/` and 31 historical planning documents. Their raw local evidence
is retired; recorded results remain historical observations, not rerunnable logs.
Pending plans, QA obligations and linked supporting documents remain; deleted
tracked plans remain recoverable from Git history. Private reference cards moved
to root `references/` with their recipe/image bytes preserved and the catalog's
link corrected. Private contents are ignored and excluded from packages.

The separate review-storage cleanup removed `local/reviews/` and its temporary
recovery folder after preserving 386 photo-related files and 61 acceptance records
beside the pilots. The user approved discarding the listed nested Git/source work
and incomplete archive. Eight scoped launcher checks passed, including synthetic
installed-CLI dispatch with review reads denied; independent review found no
material issues. These are historical checks of the launchers then present.

The user subsequently approved deleting **all** of `local/photo-tests/` and
`local/pilots/`: 2,242 files / 5,202,498,796 logical bytes, including original DNGs,
legacy accepted projects, the newly retained photo material, guides and launchers.
Both directories are now absent; no replacement backup was created. Earlier
retention statements about these folders describe checkpoints before this explicit
discard decision. Root `library/`, `references/` and configuration were verified
unchanged by file hashes and metadata; the root-library spider remains accepted
at rev-006. Application source and Git HEAD/index were unchanged. No project
migration or new photographic acceptance occurred.

### Reusable isolated browser setup

The separate `browser` lane reuses the combined storage journey's synthetic fixture
and real application-process helper. Its browser interactions cover native-coordinate
authoring, saved partial locks, scoped repair, shading revisions, synthetic acceptance,
accepted/Draft editable exports, a fresh application/browser restart, saved framing,
writer contention, stale authoring rejection and stale-effect recovery. It supplements
the combined journey's independent native/framed/series reconstruction assertions;
it does not create another processing implementation.

From a repository checkout, using the existing native ARM64 Python 3.12 application
environment, install only the additional hash-locked browser packages:

```sh
rtk proxy .venv/bin/python -m pip install --require-hashes --only-binary=:all: --no-deps --target "/path/to/browser-packages" -r requirements-browser-macos-arm64.lock
rtk proxy .venv/bin/python -B tests/run_browser.py --packages "/path/to/browser-packages" --evidence-root "/path/to/browser-evidence"
```

Replace the placeholders with selected paths outside the checkout, using a fresh
package target isolated from the application environment. Setup requires the
explicitly approved public package downloads (or verified local locked wheels).
The runner requires `--packages`; it validates the selected API, dependencies and
bundled driver without ambient package fallback before creating evidence or launching
a browser. An incomplete target fails with a setup diagnostic; it is never repaired
or downloaded automatically. The runner
uses already-installed Google Chrome; it never downloads browsers or models.
The lock pins Playwright and its dependencies, not the separately installed Chrome
version; the test records the actual versions. Use a fresh target directory for a
future lock update rather than mixing installations. See the official
[Chrome channel guidance](https://playwright.dev/python/docs/browsers#google-chrome--microsoft-edge).

The runner captures commands, exit status, screenshots, traces and test data in a
fresh directory under `--evidence-root`, without overwriting earlier runs. Omit
that option to use a fresh system temporary directory. Its exact evidence path is
printed; retain needed evidence before system temporary cleanup. Neither option
falls back to `local/`. Profiles/downloads are
new and test-owned. Native socket temporary storage uses a separately recorded short
`/private/tmp/im-browser-*` directory; Chromium on macOS uses
[`MAC_CHROMIUM_TMPDIR`](https://chromium.googlesource.com/chromium/src/+/main/base/files/file_util_apple.mm),
not `TMPDIR`. No existing user profile or photo project is opened or changed.
Missing setup, unsupported platform, launch errors or assertion failures in the
explicit lane fail. Ordinary pytest runs report the unselected browser lane as a
prerequisite skip; that skip does not supply browser evidence.

The existing 1,800-second timeout sends SIGINT then SIGKILL to the owned process
group and records exit 124. Operator-interruption cleanup is not established by
this runner; timeout checks do not prove that separate behavior.

The runner uses one macOS OS sandbox: external outbound networking and writes
outside the two recorded test roots are denied; loopback remains available. Native
socket/write negative controls must pass before Chrome starts. macOS rejects nested
sandbox profiles, so this explicitly approved synthetic-only test disables Chrome's
internal sandbox inside that outer boundary. It never uses this mode with private
photos or external pages. This is write/network confinement, not a universal read
sandbox. The settled Chrome 156.0.8078.48 / Playwright 1.64.1 run passed the complete browser
case (57.95 s), including both actual application PIDs, keyboard/pointer coordinates,
new support/partial locks, accepted/Draft editable exports, writer contention,
stale-input rejection, and stale-effect disable/export recovery. Native external
network and outside-write probes were denied; Chrome itself returned
`ERR_ACCESS_DENIED` for the external negative control. The original combined
storage/reconstruction case also passed after the shared expected-opacity helper
change (32.58 s). The unselected browser case skipped explicitly with no browser
packages on Python's path. The prior broad deterministic/model evidence applies
to unchanged behavior and was not repeated. These are synthetic browser/computational
results; human photographic, usability/accessibility and regular-use validation
are **not evaluated — excluded by user approval**. Missing flower/dragonfly assets
remain separate gaps; full I10 or complete end-to-end certification is not claimed.

## DNG as-shot white-point fallback — 2026-10-21

Synthetic RAW-boundary checks exercise real TIFF tag parsing and white-balance
math, with LibRaw postprocessing replaced only at the expensive decoder boundary.
They cover single, dual and triple calibration profiles, reversed dual profiles,
both TIFF byte orders, analog balance, matching/mismatched calibration signatures,
custom xy illuminants, malformed/contradictory inputs, explicit daylight and saved
master reopening. Expected single/dual results use independently evaluated
rational arithmetic; a nontrivial triple blend uses independently compiled Adobe
DNG SDK equations as a numeric reference.

Final local verification passed 795 tests with three skipped; Ruff lint/format
and mypy passed. Independent review's duplicate-tag finding was reproduced and
fixed with failing-then-passing boundary tests; its targeted follow-up reported
no material improvements. Explicit non-primary as-shot profiles also fail before
processing. A built wheel contains the new helper and its complete BSD notice,
with no photo/private-project/planning assets or personal paths. Two earlier
daylight projects reopened with their master identities and saved files unchanged.

The numerical comparison exercised 35 white points against SDK revision
`de700ad461e35af50b28b861943a0b0753b10929`. That older SDK retains the published
325-mired table typo. The original discrepancy was retained, then the reference
was rebuilt with only the documented `u=0.24702` to `u=0.24792` correction used by
Colour v0.4.6. Maximum absolute differences were below `1.1e-11` K, `1.9e-13`
tint units and `2.3e-15` for weights. These are implementation comparisons, not
estimates of photographic colour accuracy or a full SDK rendering comparison.

Two private Pixel 8 DNGs (pink flower and a previously tested marigold) also passed
actual native rawpy 0.27.1/LibRaw 0.22.1 project creation and saved-master reopen.
Both produced oriented 3072 × 4080 RGB16 masters with non-8-bit sample values,
selected their capture-specific third calibration and retained camera/as-shot
development rather than daylight. Original capture SHA-256 hashes were unchanged.
No development or photographic acceptance was recorded. Private captures, project
assets and local numerical-reference artifacts are excluded from distribution.

The fallback preserves the existing LibRaw rendering backend; it does not claim
complete DNG 1.6 colour/profile processing or matching the phone's JPEG/HDR image.
Human colour and photographic review remain pending.

## Fade into background — implementation evidence

The feature uses canonical oval/arc geometry, complete saved settings and one
background-targeted colour blend. Tests exercise strict inactive settings, stable
UUIDs, full replacement, additive protection/partial locks, exclusive legacy mode,
alpha staleness, publication recovery, legacy file sets, authenticated saved maps,
delayed responses and independent UI drafts. Task completion suites passed 180,
296, 281, 219 and 123 checks respectively; these overlap and are not additive.
Three further multi-head branching fixtures passed for oval, arcs and both, including
opposing arcs, lateral influence on a neighbouring stem, protected partial alpha,
burgundy target and series alpha/hidden-RGB preservation.

After review fixes and current-main integration: **923 passed, 3 skipped**,
exit 0 (189.76 s), with no
warnings. Skips require explicitly installed SAM/ViTMatte caches and match the
baseline optional inference checks. Ruff lint/format and mypy (22 source files)
passed. Commands were Ruff `check src tests --no-cache`, `format --check src tests
--no-cache`, mypy `src`, and pytest `-q -p no:cacheprovider`, using the existing
environment described below; full raw output is retained locally.

Two different fresh read-only implementation reviews completed in sequence:
explicit Ponytail, then regular engineering review after owner repairs. The owner
fixed stale comparison policy and successful duplicate-stage retention, then the
regular review's active-mode export reconstruction instructions. Its targeted
independent recheck found no remaining material improvement. The last metadata
repair had 3 failing portable replay regressions before correction and 3 passing
after; the affected export/reconstruction suite passed **280 tests**, exit 0
(46.88 s), with no warnings. Rendering was unchanged by that last repair.

Hosted CodeRabbit reviewed all 28 feature files on MR #25. Its two findings were
verified and fixed: Disable now submits saved geometry with only the master
switch OFF while preserving unapplied drafts; the native/series transparent
hidden-RGB contract is clarified without changing pixels. Four new page-handler
cases failed before repair. After repair, all **82 page checks** and **47 connected
viewer/coordinate checks** passed (6.90 s / 28.79 s, both exit 0). A targeted
independent recheck found no material improvement. The final Disable repair was
checked through the shipped-page Node harness and source review; the earlier
actual browser walkthrough below was not repeated for this delta.

Native and active-series delivery tests copy BOTH folders and make the original
project unavailable before reconstructing from delivered files. Independent scalar
P/A/Q tests cover identity, enlargement, reduction and strong aspect changes.
Native-first failure, visible uncertain durability, identical retry, tampering and
collision checks preserve prior usable output. These are synthetic deterministic
checks, without new inference or model downloads.

A frozen local 3072×4080 flower project was cloned for evaluation. Four operand
hashes and three complete 1101-sample paths reproduced the old light→dark→light
shading defect. Six project-control drafts covered oval-only, arcs-only and both,
each with highlight preservation OFF/ON; independent Shadow fade stayed at 38%
with its highlight setting unchanged, and saved alpha hashes stayed exact.
With this feature's highlights OFF, all three adjacent paths decrease from opaque
tip strength about 90% (oval) or 95% (arcs/both) to zero at the centre, without
reversals. Highlight-ON paths show source-dependent local variation, as intended.
The implementation owner inspected full colour/OFF, selected/combined/effective
maps, native tip crops and endpoints/junctions. No new visible band or seam was
found in these placements. This is assistant photographic evaluation of drafts,
not human acceptance or a universal brightness guarantee.

The supplied flattened branching reference was inspected for intent only. No
suitable editable branching source was established; actual branching-photo
validation remains pending. Synthetic branches do not close that evidence gap.
Private photographs, settings, hashes, full traces and viewing sheets remain local
under ignored evaluation storage and are excluded from distributions.

Fresh-process measurements at 3072×4080 (one observation each):

| Arcs | Geometry | Combined PNG conversion/encoding | Peak process RSS |
| --- | ---: | ---: | ---: |
| 1 | 0.166 s | 0.069 s | 346,882,048 bytes |
| 32 | 3.955 s | 0.096 s | 366,755,840 bytes |

These measure geometry plus combined-map encoding in a fresh Python process;
they exclude full HTTP, saved-layer validation/rendering, exports and concurrent
viewer activity. They are neither a calibrated benchmark nor a supported RAM limit.
The 64-row implementation avoids per-arc full-frame buffers; admission estimates
are separate from measured resident memory and available RAM.

Actual loopback-browser observations are distinct from the Node DOM harness:
oval centre and arc transition handles moved with registered native coordinates;
keyboard fields, negative bend, direction flip, zoom/pan, selection, keyboard Add,
duplicate/remove/cancel and explicit candidate rejection were exercised. Applying
oval/arcs settings round-tripped saved values while retaining unrelated background
draft values and independent Shadow fade 38%. Numeric alternatives and focus were
observed; this is not a screen-reader/accessibility certification.
Selected, combined and effective saved maps, display-only opacity, Fade OFF,
disable without candidate opt-in, re-enable of retained oval/arcs and invalid-value
recovery were observed. A real framed draft export completed with both presentation
and native editable folders and the keep-both instruction visible in the browser.

The manual walkthrough and CLI `run --help` / `export --help` were checked against
the delivered controls and arguments. Actual integrated sdist (80 members) and
wheel (29 members) were inspected: feature Python/UI files present; development
plans, local photo/evaluation assets, VCS metadata and personal absolute paths absent.
No installation or dependency download was performed.

Verification used the user's existing Python 3.12.14 environment with Pillow
12.3.0, while the repository pins Pillow 13.0.0. Exact pinned-environment
certification remains unperformed. Browser, photographic, automated and human
acceptance claims above are deliberately separate; human photographic acceptance
and a representative editable branching-photo evaluation remain pending.

## Requested Result exports — original component evidence

Requested-export tests exercise the default five-file Result delivery, independent
black/transparent alternatives in all three geometry modes, and separate native
editable recovery. They check exact uint16 samples and partial-value protection,
same-size PNG8 conversion/profile, explicit accepted/draft selection, strict file
membership/headers and current source/revision/operand authorization before reuse.
Fault cases include corrupt/nonregular members, raw input changes during hashing
or final sync, exclusive publication, late identical races and retained failed stages.
Real subprocess checks exercise project-lock contention and repeat reuse separately
from forced fresh rendering using saved assets in a clean target. A standalone
subprocess reconstructs native Result from delivered independent F/A/W/opacity/B.

Native synthetic browser observations exercised unchecked defaults, separate
alternatives, native-only editable controls, unsaved margins/series dimensions,
keyboard export/retry, visible reuse and corrupt-member errors. Unsaved guidance
and exposure fields remained visible. A configured 6×4 synthetic library export
left its gallery JPEG hash and all existing project files unchanged. Packaged page
tests and native browser observations remain distinct evidence. These checks do
not establish full-photo performance, installed activation, real model inference,
print calibration or human photographic/composition/accessibility acceptance.

## Unchanged effects requests

The deterministic checks exercise repeated cleanup, shading rebuild/opacity,
exposure and Shadow fade area/amount/disable, background and spatial Fade into background
submissions through
the shared operation owner. They check same revision/assets, independent draft
and acceptance state, current identity/permission validation, meaningful changed
protection/provenance, final input rechecks and failed-stage diagnostics.
Geometry-omitting shading disable is checked with and without prior shading,
changed/invalid geometry and legacy proof. Reused exposure/fade Reset checks paired
controls and unrelated drafts, including failed and mismatched completions. CLI,
viewer protocol/page handlers and latest-result gallery recovery remain connected
to that owner. Restore A with latest B must not turn reuse into new generation.
Spatial cases cover ON/OFF/inactive shapes, numeric equivalents, actual protection
bytes, metadata-only protection changes, inherited saved-output bindings and matching
reused Disable without consuming pending geometry. Cold semantic geometry validation
is counted separately from new effects-output W generation; warm reuse retains the
existing validation cache and mandatory binding/hash checks.

Model and W-generation sentinels demonstrate routing and avoided work at those
boundaries. They do not measure real inference speed, visual quality or human
acceptance. Saved asset replay, extracted-package execution and native browser
observations are separate evidence scopes. Unknown execution/request provenance
computes normally; passing mathematical checks do not justify broader reuse.

## Current Result gallery

`tests/test_previews.py` exercises synthetic imported-photo publication, native scalar
composition, external footer geometry/profile, state/derivative failure ordering,
preserved collisions, filename-byte limits, saved-only completed resume, explicit
CLI/HTTP recovery and real process contention. The shipped-page harness checks
pending/repair status, busy controls and unsaved-form retention without implicit
polling writes. Stub inference is not real-model or photographic acceptance. Native
browser observations, package contents and resource measurements remain separate
evidence; automated checks alone do not establish full accessibility or durability
after physical power loss. See the [gallery contract](file-contract.md#current-result-gallery).

## Fixed-size series framing

The ignored `local/series-framing/` development artifacts were intentionally removed
on 2026-10-28. The observations below describe their original runs; the raw logs,
synthetic fixtures and package copies are no longer retained in this checkout.
That directory is not required to install, operate or test the application.

Historical implementation evidence below is synthetic and bound to frozen application
inputs recorded with candidate `5ffcc99254b3d6b884844bfbb472f303478dd77ba8be755d3557e927c3b8de41`.
The independent review, representative resource measurement, package inspection and
observed synthetic browser journey are complete. Root's full suite passed 746 tests
with three optional cache skips. Final lint/type/format checks passed after one
AST-equivalent test-formatting correction and a passing affected application test.
No human photographic or full accessibility acceptance is claimed.

- Checkpoint 1: 170 series/framing/CLI/background tests passed, exit 0, with
  unchanged captured inputs (`local/series-framing/1792596003246821000-checkpoint1`).
- Checkpoint 2: three persistence/reuse tests passed, exit 0, with 33 deselected;
  two real processes contend over one raw digest, and pre/post-replace failures
  preserve settings or expose the actual visible digest/reload requirement
  (`1792596226316476000-checkpoint2`).
- Sampling oracles compare independent float64 ideal coordinates separately from
  effective Pillow float32 boxes. Six reduction/enlargement/singleton/strip-order
  fixtures measured contribution error <=0.001166732 RGB16 units against the
  declared 0.125 target, alpha error <=2.918983e-8 against 2e-6, and centre phase
  <=1.760276e-6 output pixels against 1/64. The independent coefficient-difference
  bound also passed. These are observed fixtures, not universal error guarantees
  (`1792595713935647000-task2-oracles-green`).
- Full-grid sampled backdrop comparisons, genuine negative filter lobes, hidden
  zero-alpha colours, bounded alpha quantization scratch, TIFF/PNG readbacks,
  selected/working/accepted separation, immutable reuse/failure preservation and
  fresh-process saved-only CLI replay are exercised by the retained application tests.
- Shipped-handler tests passed all four new series scenarios. Subsequent combined
  viewer/series/page regression passed 144 tests, exit 0, with unchanged inputs
  (`1792596908826041000-viewer-series-handler-regression`). Node DOM tests exercise
  shipped functions and controlled browser boundaries; they do not establish
  actual browser rendering, keyboard usability or file-picker behavior.
- A subsequent source-record identity regression failed before adding the exact
  source byte hash, then all ten selected series export/CLI tests passed
  (`1792597060481583000-series-source-record-green`). Add margins identities are
  unchanged by this series-only field.

All stems above refer to ignored local raw `.log`/`.json` pairs with exact commands,
exit status, timing and input hashes. They are local evaluation evidence, excluded
from distributions and Git. Inherited framing evidence below remains separately
labelled; its historical 699 passes/three optional cache skips are not new series proof.

### Independent review and actual browser observations

The fresh, read-only independent reviewer reported **No material improvements
recommended** on the unchanged 20-file candidate and 46 runtime/test/config inputs.
Their 48 additional numerical cases exited 0; maximum alpha error was
1.2200124044348115e-7 and contribution error 0.005682509865437169 RGB16 units.
This native review report adds source/numerical evidence; it supplies neither
photographic acceptance nor a universal numerical bound.

Root exercised the real Brave UI under production CSP with synthetic saved data:
selected `rev-004`, working `rev-005` and accepted `rev-003` remained distinct.
The selected unaccepted revision disabled the accepted-export button. Preview
showed 400×500 dimensions, bounds, 60-pixel side margins, approximately
216.02-pixel top/bottom clearance and 2.72× enlargement. Keyboard numeric/slider
linkage and literal Unicode/HTML-like names worked. Saving/reopening in a second
tab preserved the exact name and settings; a real file picker loaded a portable
preset into the unsaved form while retaining the saved photo snapshot.

The draft export used selected `rev-004` and 15% margins, including transparency.
The accepted export used selected `rev-003` and visible unsaved 15.1% margins.
Root read back both 400×500 deliveries: uint16 TIFF with non-257 samples, profiles,
PNG modes/partial alpha/zero RGB at zero alpha, member hashes and privacy checks
passed (exit 0). Their saved backgrounds were respectively `#16304B` and
`#203040`, rather than the working revision's `#291A35`. Acceptance did not change.
A competing tab save made the first tab's save visibly stale while retaining its
fields; explicit Reload recovered the actual second-tab snapshot. Dirty native
Add margins Left=7 survived mode/file/series actions and reload.

An apparent accessibility-tree slider value after file load was an inspection
cache artifact: actual keyboard movement proved the correct underlying value;
no behavior change was made. Changing settings during a large preview kept the
old response invalidated, but no artificially delayed real-network response was
forced. The original server process ended during interruption; restarting
preserved all 638 existing synthetic project/export file hashes. A browser
blocked-page warning was respected, and the user later opened the local round
fixture manually. Root then completed the remaining synthetic journey in Brave Private: a real
round-project file picker reused the shared preset (400×500, 15%) into an unsaved
form, preview/bounds showed 60/60/110/110-pixel margins and 4.75× enlargement, and
Save was explicit. Direct state inspection confirmed different masters and
independent saved snapshots: the long project retained `Second tab saved` at
16.3%, while round saved `Synthetic shared series` at 15%. Tall preview reported
135.34/135.34/25/25-pixel clearances, 5.17× enlargement and the height-limited
exception. Source-edge preview reported 60/60/66.25/66.25, 5.83× enlargement and
the captured-edge warning. Screenshots were visually inspected; the actual file
picker Cancel preserved the edge form and preview. The private browser console
showed only a pre-existing favicon HTTP 403, with no application JavaScript or CSP
errors visible. No security settings were changed.

This completes the observed synthetic browser journey with bounded claims:
there was no complete network trace, forced live out-of-order response injection,
actual download-to-disk assertion, full accessibility audit or human photographic
acceptance. Controlled handler tests cover forced response ordering, malformed
file cases and download bytes separately.

### Representative resource measurement

One synthetic 3000×2000 source was prepared through normal project, recorded-guide,
stub-matte, saved-background and series-save controls. No model download or real
inference ran. Separate fresh Python processes measured exactly one default
4000×5000 export (with RGBA8 variant) and its 1280×1600 reduced preview.

| Measurement | Export | Reduced preview |
| --- | ---: | ---: |
| Operation latency | 4.6506 seconds | 1.1047 seconds |
| Process peak RSS, macOS bytes | 750,387,200 | 638,976,000 |
| Canonical sampling estimate, bytes | 302,949,184 | 108,559,856 |
| Retained native foreground/alpha, bytes | 48,000,000 | 48,000,000 |
| RGB16 output buffer, bytes | 120,000,000 | 12,288,000 |
| Filtered alpha, bytes | 20,037,888 | 2,078,208 |
| Scalar intermediate, bytes | 16,960,320 | 5,448,080 |
| Strip transfer/native scratch, bytes | 13,750,016 | 12,300,032 |
| Coefficients, bytes | 183,808 | 133,984 |
| Row/allocator allowance, bytes | 84,017,152 | 28,311,552 |

The later RGBA8 variant is 80,000,000 bytes and is processed sequentially after
RGB16 release/readback; it is not added to the simultaneous RGB16 estimate.
Preview server initialization took another 0.1643 seconds. The estimate accounts
for sampling buffers and retained inputs; **it does not bound whole-process RAM**.
Measured process peaks include the surrounding validation/encoding/readback and
allocator lifetime. These one-run measurements do not cover supported extreme
sizes, guarantee available RAM or establish photographic quality.

Actual export admission observed 34,672,177,152 free bytes against the unchanged
10,737,418,240-byte reserve plus 1,114,097,152 pending bytes. The complete stage
immediately before publication and published five-member delivery each contained
120,674,213 logical bytes (120,692,736 allocated). No stage remained afterward;
all native project input hashes were unchanged. TIFF was 5000×4000×3 uint16 with
a 588-byte ICC profile. The reduced preview PNG was 125,455 bytes.

Raw export/preview log+input-hash JSON stems:
`1792603481515345000-representative-export-measurement-corrected-invocation` and
`1792603509379832000-representative-preview-measurement`; both exited 0 with
unchanged inputs. Detailed records were beneath ignored
`local/series-framing/1792603392951081000-resource-fixture/`, retired as noted above.
The initial measurement harness invocation exited 1 before calling export because
it used an incorrect keyword; correcting it to the implemented
`framed_transparent` argument produced the sole completed export above.

### Settled application verification

Root's complete deterministic suite exited 0: **746 passed, 3 skipped**, with
unchanged captured inputs (195.55 seconds including command overhead; pytest
reported 194.85 seconds). All three skips require explicitly installed pinned
SAM/ViTMatte model caches; no assets were downloaded or real inference implied.
Raw stem: `1792603569077075000-final-full-suite`.

Full Ruff check exited 0 (`1792603764677463000-final-ruff`). Mypy exited 0 with
no issues in 20 source files, 17.20 seconds
(`1792603765088686000-final-mypy`). The first formatting check exited 1 for
one long raw-source-hash assertion in `tests/test_series_framing.py`; the other
41 files were formatted (`1792603764949617000-final-format`). Ruff changed only
that assertion's line wrapping; exact AST equivalence and the bounded diff are
recorded in `1792603842905889000-targeted-format-ast-proof` (exit 0; this intentional
format operation correctly records changed test bytes). Production source is
unchanged from the independently reviewed and fully tested candidate.

After formatting, the affected real export round-trip test passed (1 test,
exit 0), that file's Ruff check passed, and the complete format check passed
(42 files already formatted). Raw stems are
`1792603851042334000-formatted-source-record-roundtrip`,
`1792603851041054000-formatted-series-test-ruff` and
`1792603851041732000-final-format-after-bounded-fix`. Their input hashes remained
unchanged. The full suite/mypy were not repeated for an AST-equivalent test-only
format change; the record distinguishes their tested bytes from this final
formatting proof.

### Portable bytes and delivered-package privacy

The shipped download handler generated exactly 224 canonical UTF-8 bytes for a
Unicode/HTML-like preset name; the canonical Python parser accepted those bytes.
The Blob type, filename, URL release and absence of project-save posts passed.
This controlled DOM/transport check initiated no actual browser download and does
not claim a file landed on disk. Raw stem:
`1792603573783174000-shipped-download-bytes-canonical-parser` (exit 0).

An offline, dependency-free wheel build used the already installed build backend.
Its 27 actual members include the new renderer and UI, exclude plans/tests/local
evidence/VCS, contain no personal-path/local-evidence markers and retain exactly
the ten declared pinned dependencies. Wheel SHA-256:
`2f724cff0d49ca4985bfa4dc6917cc763fce0d113e11b370f496760913076814`.
Build/inspection exited 0; pip disclosed an unwritable user cache and disabled it.
Raw stem: `1792603610067323000-offline-wheel-inspection`. No installation or
download occurred. The actual representative delivery also passed five-member,
metadata/profile, path/privacy and file-hash inspection (exit 0), raw stem
`1792603639586263000-representative-delivery-privacy-inspection`.

## Framed export reuse cleanup — 2026-10-20

Identical framed exports now remove only the current attempt's byte-verified
duplicate stage after publication validation and successful parent-directory sync.
Published delivery bytes and identity remain unchanged. Failed validation or reuse
sync retains the duplicate; a cleanup failure separately reports successful
publication and the stage path, without implying that partially removed staging
files are intact. Earlier failed stages are preserved.

Five focused synthetic regressions cover repeat export with and without RGBA,
unchanged project/delivery bytes, preservation of earlier stages, a same-size
delivery mismatch, reuse parent-sync failure and partial cleanup failure. Against
the original writer they produced three expected failures and two passes;
after the repair all five passed. The complete default pytest suite then passed
699 tests with three optional real-model tests skipped because their explicitly
installed cache variables were unset. No tests were deselected from that full run.
Ruff lint, formatting and mypy checks passed. Captured source/test/configuration
hashes were unchanged during each verification command.

These checks used the selected source tree, synthetic saved projects and offline
settings. They establish the bounded filesystem lifecycle behavior; the historical
browser and image-readback evidence below remains applicable to unchanged UI and
raster behavior. No new real-model or human photographic acceptance is claimed.

## Actual browser journey and export readback — 2026-10-20

The orchestrator completed the synthetic journey in the user's already-loaded
private Brave window through native computer use. The browser extension had been
showing a different blocked normal-window tab; no browser security setting, Host,
Origin or capability guard, or CSP was changed. Observed client hints identify
Brave/Chromium 154 on macOS, not the exact installed build. The actual production
CSP matched the unchanged page script, and PNG framing previews decoded and drew
successfully. Two retained unmodified JPEG screenshots show the native canvas,
margin controls and framing preview within its sidebar fieldset.

Actual UI observations cover whole-pixel rejection/recovery, Set all sides,
Centre image, manual margins, native zoom and window resizing, stale revision/field
invalidation, and an older delayed preview arriving after the newer displayed
preview. Framing reset/reload/save/export preserved independent unsaved exposure,
fade, cleanup, shading and native-guide drafts before deliberate page reload.
A second tab's stale null-digest save was rejected with its fields retained;
Reload recovered the saved preset. The declared post-replacement directory-sync
fault left Left 17 visible, reported durability uncertainty, disabled Save and
required Reload. No successful fsync or rollback is claimed for that failed save.

A subsequent keyboard-only observation verified Tab/Shift-Tab traversal through
the labelled numeric fields, numeric editing, Space activation of Set all sides
and Reset, and Return activation of Centre image. These edits remained local to
the browser; saved data and code were unchanged.

After free disk exceeded the unchanged 10 GiB reserve, the browser exported
accepted rev-005 twice to the same destination and draft rev-006 separately, using
unsaved margins 9,7,4,5. Each resulting delivery has exactly five files and the
correct accepted/DRAFT label. Prepared readback of these actual browser-created
files passed (exit 0), followed by supplemental literal contract assertions
(exit 0). They verified both complete native RGB16 crops against independent
scalar fixture expectations, every outer backdrop pixel, native RGBA8 samples
and zero outer RGBA, full RGB8 quantization, exact geometry/member/hash sets,
master/revision/native-asset hashes, and 621 partial alpha samples per revision
including protected alpha16 value 26214. Export reuse was observed in the browser;
readback verifies one exact accepted delivery identity without re-exporting.

All ten export files and the raw saved 17,7,4,5 preset remained unchanged through
page reload and restore. Original capture absence and retained synthetic capture
identity were checked. Restore produced working/accepted rev-005, preserved the
four original state/source/recipe/guide files in recovery, and restored the saved
draft digest. The final native point at (17,23) remained an unsaved browser edit.
The readback left all 226 project files unchanged. Production and test bytes remain
identical to the canvas-selector candidate; only this evidence account changed.
No backend/model/full-suite check was repeated.

Current native rev-005/rev-006 image requests returned 200. The earlier generic
404 header was retained error text; its exact historical failing request remains
unknown. The bounded post-reload console observation showed favicon.ico 403 and
no CSP violation; it is not a complete browser-history or security audit. Keyboard
and UI observations are not full accessibility certification, real-model evidence,
maximum-size performance proof or human photographic acceptance. The actual J1
sequence and owner readback are recorded. All three independent result scopes,
affected renewals and final gate reconciliation are complete. The final verification
review concluded: “No material improvements recommended.” The synthetic Q9/J1
verification gap is closed.

## Native canvas layout repair — 2026-10-20

A user-provided screenshot and DOM inspection identified the initial framing
canvas covering the page with a dark layer. The existing global `canvas` rule
positioned it absolutely at the page origin, with full width and its initial 1:1
aspect ratio. That rule was originally written for the single native authoring
canvas inside the positioned viewport.

The correction scopes that unchanged positioning rule to `#canvas`. The framing
canvas now uses its existing normal-flow sizing; the shared canvas focus style
remains. No JavaScript, request/security behavior, bitmap ownership, native-coordinate
logic or persisted data changed. Exact byte correspondence and the frozen narrow
delta record the one-selector production change; static checks do not establish
browser rendering.

The actual browser observations above establish visible initial/preview layout,
working controls after resizing and native-coordinate authoring on this repair.
Node tests use stubbed geometry and cannot prove browser layout. Backend/model/full-suite
checks were not repeated; their results remain historical evidence for unchanged
behavior. The affected independent verification review is complete with no material
improvements recommended.

## Reduced framing-preview verification repair — 2026-10-20

Independent verification review found a test gap: the prior literal pixel oracle
used 1:1 output, while the reduced-preview checks asserted dimensions and allocation
bounds. No production sampling defect was observed. A new nonsquare asymmetric
case reduces a 6×5 virtual canvas to 4×3 and lists every expected RGB8 sample
independently, including two native-image pixels and ten saved-backdrop pixels.

Two isolated test-owned copies of the renderer change only the x or y sampling
offset from pixel centres to pixel edges. Each produced the intended pixel-assertion
failure (exit 1). The unchanged production renderer passed the new oracle and the
existing bounded-preview check (2 passes, exit 0). Production files were never
rewritten for the RED witnesses. Changed-input lint/format checks passed.

The 693-pass full run below remains the actual historical full-suite result; the
augmented suite was not rerun and no aggregate count is claimed. Exact source
hashes and AST correspondence establish that production and all pre-existing test
bodies are unchanged. Only the new reduced-preview oracle and this evidence account
were added. Unchanged Pillow, resource and model evidence was not rerun. The affected
verification reviewer subsequently closed this test gap. Later actual-browser Q9/J1
evidence above has also completed its affected verification review.

## Saved framing controls candidate — 2026-10-20

The renewed coherent deterministic suite passed **693 tests**, with three explicit
missing-model-cache skips, in 175.11 seconds (exit 0). All source/test/dependency
inputs stayed unchanged during that run. Final Ruff lint and format checks passed
(51 files); mypy passed for 19 source files. After the suite, one blank import
separator in a test was corrected for Ruff; its Python AST is identical and the
tested body plus both hashes are retained. Application code stayed unchanged until
the later CSS-only native canvas layout repair described above.

New behavior checks cover optional source-bound preset absence and validation,
foreign/corrupt/symlink preservation, two actual processes exercising the canonical
writer lock and raw-byte CAS, and failures at temporary creation, file sync,
replacement and directory sync. Real HTTP tests obtain the preview identity from
actual snapshot entries and exercise PNG transport, authentication/origin/body
bounds, stale enabled effects, raw-manifest changes, nonblocking render contention,
disconnect release and recovery. Shipped-page Node scenarios cover independent
forms, local reset/reload, explicit exports, uncertainty recovery, native guide
coordinates, out-of-order responses, pending bitmap decoding and bitmap closure.

The first full run exposed four ordinary-polling regressions: an added snapshot
state-byte check rejected legitimate operation completion. The repair preserves
the existing action-first snapshot ordering and permits pointer progress while
retaining source and exact consumed-manifest checks. All 37 affected tests passed,
including deterministic completion ordering and source/manifest replacement
counter-tests, before the renewed full suite. Assertions were not weakened.

A real HTTP preview of a virtual 10000×10000 canvas from a saved 96×72 synthetic
source returned a 1600×1600 RGB8 PNG in 0.091 seconds. Process peak RSS was
85,917,696 bytes, compared with a pre-request high-water mark of 66,879,488 bytes;
the PNG was 11,821 bytes and every project file hash remained unchanged. Allocation
instrumentation separately checks that preview sampling does not allocate the
expanded full canvas. This is one bounded observation, not maximum native-image
performance proof. This resource observation predates the snapshot-polling
compatibility repair; the measured preview-rendering path was unchanged. It is
not a new whole-process measurement of the repaired snapshot or a maximum-size claim.

The combined synthetic browser fixture includes boundary-reaching legs, 621
partial samples, a protected alpha16 sample of 26214 and saved nonuniform
backdrops. Its original synthetic capture is retained away from its original path;
saved-only reopening succeeds. A separate copy completed nine real HTTP journey
events: snapshot-derived preview, save, stale CAS rejection, post-replacement sync
uncertainty, accepted export and identical reuse, explicit draft export, restore
and fresh-server preview. Independent decoded readback compared both deliveries'
entire native RGB16 crops to scalar composition, every outer pixel to saved backdrop
edges, native RGBA8 samples and zero outer RGBA, exact member/hash sets and raw
revision identities. Source preset and accepted pointer survived restore, saved
native assets and prior deliveries stayed unchanged, and the pending browser
fixture's hashes remained unchanged.

Initial browser navigation was blocked by Brave (`ERR_BLOCKED_BY_CLIENT`); the
in-app browser was unavailable. The local HTTP page returned 200 with the expected
CSP, but no application UI action or security change occurred. This establishes
neither browser rendering under CSP nor keyboard/canvas behavior. The later actual
browser journey above supplies those observations separately. Node/HTTP checks do
not substitute for browser evidence, independent result review, human photographic
acceptance or real model inference.

## Framed presentation candidate — 2026-10-20

The settled deterministic suite passed **663 tests**, with three explicit
missing-model-cache skips, in 157.05 seconds (exit 0). Ruff lint and format checks
passed for 40 files; mypy passed for 19 source files. The isolated environment's
dependency check passed. Tests selected this checkout's `src`, removed the two
explicit model-cache environment variables and set Hugging Face/Transformers
offline flags. All 44 recorded source/test/dependency input hashes remained
unchanged during the full run.

New application checks cover literal asymmetric geometry; strict integer, shape
and output limits; non-257 RGB16 samples; an independent scalar composition oracle;
nonempty protected partial/opaque pixels; saved cleanup/exposure/fade/shading once;
TIFF/PNG/profile readback; zero RGBA margins; native export compatibility and
explicit draft labels. Actual CLI processes exercise saved-only replay after the
original capture is moved away, busy locks and invalid requests. Fault checks
cover initial semantic/raw-byte correspondence, changes during rendering, stale
enabled effects, low disk, corrupt raster readback, unexpected delivery members,
symlinks, and failures before rename or during parent sync. Prior work is preserved.
The initial framing tests failed for the absent module/API before implementation.

Independent review identified a retained RGBA render buffer. Two added regressions
failed before the repair, then passed: the real NumPy buffer is released before PNG
readback, and a save failure closes the real Pillow image while preserving prior
exports and accepted state. The transparent image now closes explicitly in
`finally`, including on save failure. The focused framing/CLI suite passed 69 tests.

A synthetic 6×4 source with 1024-pixel margins produced a 2054×2052 canvas
(4,214,808 pixels), including the transparent variant. The warmed repair probe
took 0.230 seconds and wrote 25,327,364 bytes. Process peak RSS was 107,167,744
bytes, a 42,385,408-byte high-water increase. Row-based PNG readback replaced
expanded NumPy readback copies after an earlier probe measured a larger peak.
The renewed peak matches the probe before explicit RGBA closure; the lifetime
regression establishes release at the readback boundary without claiming a lower peak.
The disk-admission estimate for this case was 69,537,248 bytes; it is distinct
from RAM use. These observations do not establish maximum-size performance or
isolate every allocator.

This is synthetic/local implementation evidence. Independent result reviews,
human framing/photographic acceptance, browser framing controls and real model
inference are not established by these checks.

## Pillow compatibility prerequisite — 2026-10-20

Pillow 12.3.0 created two tiny synthetic saved projects, one with the legacy black
background and one with a saved backdrop. A fresh process using the isolated
Pillow 13.0.0 environment reopened those projects and reproduced their exact saved
native pixels, PNG samples, default export member bytes and identical-delivery
reuse. Both comparison commands exited 0. The normalized sRGB profile stayed
588 bytes with SHA-256
`6f6fe5cc53cd24ceeb7997fb24ce2889fdfb88d88ce4fdc5f8e25e0481294953`.
All application imports explicitly selected this checkout's `src`.

The regression suite retains that profile identity and exercises harmless 8×6
animated PNG rejection with each disposal method. No hostile allocation probe,
private capture, model inference or human photographic acceptance is claimed.
Dependency and upstream-fix provenance is recorded in
[model-provenance.md](model-provenance.md#pillow-maintenance-update--2026-10-20).

## Retained trusted-master evidence

Observed on 2026-10-18 with native ARM64 Python 3.12.14, macOS 26.5.2 and
LibRaw 0.22.1. The results below describe the trusted-master implementation and
its stated evidence limits.

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider
.venv/bin/ruff check src tests --no-cache
.venv/bin/ruff format --check src tests --no-cache
.venv/bin/mypy src
```

Recorded result: **50 passed** (exit 0); lint, format and type checks exited
0. Hash-locked binary-only installation and dependency checks passed. Built-wheel
inspection found only six application modules and package metadata, with no
photographs, private planning, personal paths or VCS data. CLI create/reopen,
explicit development approval and download-free doctor are exercised in fresh
processes. Dependency/native evidence is summarized in [provenance](model-provenance.md).

Independent source-fidelity, architecture/simplicity and verification scopes were
completed, with focused rechecks after material corrections. Corrections covered
initial publication collisions, non-finite rejected camera WB metadata, meaningful
ICC conversion regression sensitivity and TIFF-container RAW routing. All findings
closed within their scopes.
These reports and passing tests do not replace human development or photographic
acceptance.

Synthetic ingest checks exercise exact non-257 RGB16 TIFF file reload, all eight
asymmetric orientations, big-endian TIFF, misnamed signatures, JPEG/PNG8 sample
expansion, actual LittleCMS RGB8 transform, original-profile/dimension metadata,
RGB16 PNG rejection before Pillow, alpha/compression/profile/development errors.
RAW boundary stubs assert explicit AHD/full-size/gamma/WB/brightness parameters and
invalid camera-coefficient response; they cannot establish real RAW correctness.

Project tests exercise unchanged capture hashes, separate identity for development
changes, alias/symlink refusal, existing-project preservation, corrupt master and
draft rejection, reserve failures, state publication/approval faults, actual
competing-process busy/read behavior and an actually killed initial writer.
No accepted pointer ever references an incomplete candidate in these checks.
Fresh CLI processes create/reopen/approve development and run the download-free
native preflight. Synthetic approval calls model a human decision for fixtures;
no real photograph has been approved by an agent.

Native environment observed: macOS 26.5.2 ARM64, Python 3.12.14, LibRaw 0.22.1.
Package metadata, wheel hashes, licences and advisory disposition are in provenance.
Passing deterministic tests/type/lint checks are not photographic, usability,
accessibility, production safety or real RAW/backend evidence. These trusted-master
checks included no model, private photo upload, MPS/CPU inference, live assisted run or viewer exercise.
User-selected RAW/human WB/clipping/orientation review and regular-use acceptance
remain pending. Model, viewer and combined-journey evidence from that stage was
not established; later evidence is recorded separately below.

Regression checks include explicit NaN/Inf daylight project-creation cases, arriving-file collision preservation and a linear-light RGB ICC sentinel. The latter independently expects encoded sRGB [71,137,188] from RGB8 linear samples [16,64,128]; bypassing colour conversion is observably wrong.


TIFF-container RAW regressions distinguish IFD0 RGB8 preview
from the LibRaw-developed full-resolution RGB16 and cover recognized-RAW WB/data
failures, including an unsupported exception raised after opening. Only unsupported
format at opening permits ordinary TIFF fallback; its existing compression/profile
and PNG16 rejections remain exercised. The public upstream Kodak KDC also
passed actual LibRaw ingest/create/reopen/master-reload with exact direct-decoder
pixels and unchanged source. It stayed unapproved. Provenance identifies the public
source/hash; the fixture is not tracked. This is bounded actual RAW evidence, not
human photographic acceptance or comprehensive camera-format coverage.


## Selection and preparation evidence — 2026-10-18

The recorded suite with explicit local model cache passed **108 tests** (exit 0),
including the registered real SAM `integration` test; no skips. Ruff check/format,
mypy (9 source modules) and pip dependency check exited 0. Pip reported its
unwritable user cache warning while the dependency check still completed.

```sh
BLACKMASK_SAM_CACHE=/path/to/model-cache/sam2 .venv/bin/python -m pytest -q -p no:cacheprovider
.venv/bin/ruff check src tests --no-cache
.venv/bin/ruff format --check src tests --no-cache
.venv/bin/mypy src
.venv/bin/python -m pip check
```

Guidance checks exercise actual native half-open geometry, categorical labels/locks,
unknown corridors, typed roles, zero/inward-feather support, invalid inputs,
FG/BG/lock contradictions and saved partial-alpha protection. Preparation carries
nonempty partial alpha exactly; these downstream-boundary fixtures are synthetic,
not actual matting or final acceptance. Selected membership remains separate from
opacity; actual file round trips validate published assets.

Preparation identity, cache and recovery checks exercise stale master/base/draft/request/external
edit/parent and non-parent lock identities, digest/state binding at capture and final atomic-replacement boundaries, no clobber of changed drafts, corrupt
revision rejection, reserve/publication failure, real competing writer/read
behavior and a killed prepare process followed by safe retry. State alone owns
pointers; retained stages and orphans are not working/accepted data. No resume or
persistent tile cache is claimed.

Pinned real CPU SAM validates explicit image/fast processor classes, hash checks,
actual 1024 overview and native mask geometry, finite output, independently
expected normalization, warm embedding reuse and changed-master invalidation.
A fresh actual CLI journey created a synthetic RGB16 master, simulated development
approval, saved three real SAM candidates/selected membership and explicit FG/BG
trimap, and reopened the prepared revision with accepted state still empty.
Separate MPS synthetic execution passed, with identical binary masks and small
score differences; observed timings/RSS and package/advisory limits are in
[provenance](model-provenance.md). CPU remains auto default. Failure/one-CPU-retry
behavior uses injected failures, distinct from actual MPS success.

No real photograph, human trimap review, final photographic acceptance, ViTMatte
runtime, matte/export/viewer or regular-use acceptance was established by these
selection and preparation checks.
These remain explicit downstream obligations.


### Native morphology proposal verification

The earlier 96-test result and associated reviews did not exercise morphology
proposal generation. Verification including explicit saved native margins and
selected-mask influence passed 108 tests. Hand-derived non-square core/boundary grids cover erosion/dilation, zero
margins, image exterior, holes, fragile-group overlaps, separately confirmed solid
cores, BG/lock/support conflicts, saved-alpha/state preservation, invalid settings
and old-draft compatibility. The proposal is a separate unreviewed categorical
asset; no known values or human review are inferred into authoritative trimaps.
The existing real CPU synthetic project also exercised the changed proposal route;
model/device/package pins and prior independent MPS evidence remain unchanged.


## Native matting and base-export evidence

Native matting and precision export checks exercised saved-file tests, independent
arithmetic sentinels, native tile origins/positive weights and nonempty known/partial
lock regions. A recorded-guide synthetic workflow exercised distinct development/trimap/final
controls through CLI and engine; programmatic fixture confirmations are not human
photographic acceptance. Real local CPU and diagnostic MPS ViTMatte inference
verify actual pad/unpad/normalization/device/attention. Native 1024 evidence and
resource observations are in [provenance](model-provenance.md). Interruption,
stale inputs, corruption, conflicts, low space and non-clobber exports preserve
accepted state in covered paths. These native matting and base-export checks did
not certify hostile-writer exclusion, resumability, a viewer, local repair or
appearance effects; later evidence is recorded separately below.

Pending human evidence: selected private RAW orientation/WB/clipping; source-backed
trimap cores/corridors; spider/dragonfly wing/web/detail and native seams on black/
gray/white; explicit final photographic acceptance and regular-use pilot. No
private pixels were uploaded or inspected by an assistant during these checks.


## Scoped repair and working restore

Recorded deterministic verification: 179 tests passed, with three unchanged
model/setup integration tests deselected. Ruff/format and mypy passed. New checks
cover all merge policies, independent 1667/directional sentinels, saved feathered
operands, nonempty changed/outside/partial lock sets, exact RGB preservation, fresh-process replay with zero observed model
calls and an empty isolated cache, later full-rerun locks, restore without new
acceptance, unsaved-text recovery, stale/invalid inputs, low disk and publication
faults. Real CLI processes contend on the same OS lock while reads remain available;
a killed synthetic repair writer preserved source/acceptance and released its lock.
These fixture approvals are not human photographic acceptance. A moved-crop cache
mutation is rejected by its test (one model call instead of the required two).

Actual installed CPU float32 ViTMatte processed a 69×41 native crop at origin (7,5)
from a 97×65 synthetic source, with narrower feathered support and a partial lock.
The processor padded to 96×64 and returned registered native pixels. The measured
operation including loading/validation took about 4.21 seconds; process peak RSS
was 514,703,360 bytes. Exact source/accepted-state/partial-lock preservation and
saved replay passed. This small synthetic measurement is not a full-photo timing
or photographic-quality claim. Existing unchanged native matting CPU/MPS/backend
evidence remains separate; no new backend or dependency was introduced.

Human source-backed defect/scope/trimap, private RAW development, spider/dragonfly
detail/seam comparisons, final photographic acceptance and regular-use observations
remain pending. These scoped-repair checks did not establish a viewer, effects,
resumability or autonomous defect detection. Restore retains recovery bytes and
accepted state; interrupted draft replacement can require explicit text recovery.

Independent review and separate reproduction found four bounded issues in the
initial scoped-repair candidate: malformed current drafts blocked explicit recovery,
normalized saved guides could disagree with their draft digest, a default restore
could capture an intervening text edit without rejecting it, and default review lost
the saved repair crop. Eight failing regressions reproduced these defects;
eleven focused cases now pass, including invalid immutable-asset controls.
Restore uses validated exact input snapshots where needed, preserves malformed
text during explicit replacement, binds default checks to captured bytes and
retains saved crop geometry. The repaired full suite and static checks passed.


## Interrupted-work recovery evidence

Interrupted matte/repair now has durable request/snapshot validation and explicit
`status`/`resume`. Deterministic recovery tests cover paused and mid-run edits,
invalid/incomplete cache dependencies, complete-stage and pointer recovery,
whole-backend generation changes, conservative space rejection and fresh CLI
resume under actual OS writer contention. Fixture approvals are test controls.

A separate actual pinned ViTMatte CPU float32 run on synthetic RGB16 69×41 was
SIGKILLed after one verified native tile, during review-output construction
(child exit −9). Fresh-process `status` and `resume` both exited 0. Resume recorded
one reused tile and zero inferred tiles; accepted revision and all six prior
export file hashes stayed identical. Measured interrupted child peak RSS was
508,329,984 bytes; this small input does not predict full-size memory use. This
is actual backend recovery evidence, distinct from deterministic fault injection
and from pending human photographic/RAW/regular-use acceptance. Existing model
pins, loader, native geometry, quantization and inference APIs are unchanged.

Recorded recovery verification: **213 passed**, three unchanged integration tests
deselected; Ruff lint/format and mypy passed (all exit 0). At that verification,
the inspected wheel (18 entries) and source archive (55 entries) matched the
then-current modules; source tests and public docs also matched. No private asset
or personal-path content was found.

Review repairs bind recovery to the original request bytes. Matte and repair
race regressions rejected stale completed-stage publication before the fix and
now pass. Cache invalidation checks include warm reuse with complete identities;
in-memory omissions of model hashes, packages and the operation’s native context
each caused the intended assertion failure. The recorded archive inspection
followed the completed documentation.


## Local review boundary

Local review verification covers HTTP origin/host/capability and exact asset-identity
checks, executable native JavaScript transform checks, shared-lock CLI/viewer contention, draft concurrency,
malformed-draft restore and an actual HTTP synthetic guide/support/partial-lock
repair/accept/restore/resume journey. That deterministic journey stubs the expensive
model boundary; it exercises real rasterization, files, publication and rendering.
Node.js executes the shipped coordinate helper across cropped/non-square,
zoomed/panned/letterboxed/resized views, including CSS/canvas scale differences.

A separate actual browser walkthrough used a rotated RGB16 synthetic gradient
with real pinned CPU SAM and ViTMatte. New background, feathered support and 25
partially transparent locked pixels were authored through page controls. A native
point under zoom/pan saved the expected coordinates. The repair changed 875 samples;
5,405 outside-support samples and all 25 partial locks stayed exact, and the new
background core was exactly zero. Accepted export hashes were retained for comparison.
These are bounded synthetic computational/browser observations, not photographic
quality or calibrated color evidence. The environment used local packaged resources
and existing model assets; physically disconnected network and a closed assistant
were not observed. Human keyboard/usability/accessibility, user-selected RAW,
photographic review and regular-use offline acceptance remain pending.

A real viewer process was also interrupted while a full native rerun was active,
then reopened in a fresh process. The readiness marker was not observed, so the
precise interruption phase is unverified. Fresh UI status reported the interrupted
writer and Resume completed from validated saved inputs, preserving all 25 partial
locks and the accepted pointer/export hashes. Its actual tile counts are recorded
separately from the earlier successful cropped repair; no post-tile kill is claimed.

An earlier full deterministic run passed 227 tests (three unchanged model integration
tests deselected). Ruff, formatting, mypy and UI formatting passed after two test-only
import-order corrections; the affected two tests passed after those corrections.
An initial partial run was interrupted because a legacy JSON-only CLI test did not select the new
`--headless` option; that compatibility check was corrected before the full pass.


The bounded UI review repairs add six behavioral regressions that execute the shipped
page and coordinate functions with controlled DOM/transport boundaries. All six
failed for the original defects, then passed: export preserves unsaved authoring;
processing and crossing gestures cannot create guides; pending/failed crop loads
cannot remap old pixels; reload clears review confirmations and selects current
revision; resume requires saved authoring. Matching image/overlay publication is
atomic from the page’s perspective. These checks are distinct from native browser
rendering and human usability observations.

An intermediate repaired full deterministic suite passed 233 tests (three unchanged integrations
deselected). Changed page/test formatting and lint passed; the six affected tests
passed after a test-only import-spacing correction. Python source/type inputs
are byte-identical to the successful mypy run. Actual browser export retained
a new unsaved guide; a real CLI restore followed by page reload cleared both review
checkboxes, selected the current revision and rejected acceptance without a new
confirmation. Long recovery controls fit 1,000- and 800-pixel desktop widths;
accepted export hashes stayed exact. No model inference was repeated for these frontend repairs. Human acceptance obligations remain pending.

The final review-window candidate added two dispatch-guard regressions, bringing
that page-test set to eight. A delayed save POST blocks guide/group authoring even
when an idle state poll arrives; a rejected POST releases controls while preserving
unsaved edits and allowing subsequent authoring. Both failed before their repair.
That final candidate passed **235 deterministic tests**, with three unchanged model
integration tests deselected; lint, formatting and type evidence passed as recorded
above. The earlier 227- and 233-test runs remain historical evidence, rather than
counts for the same final candidate. The subsequent review fixes below have their
own verification counts.


### Review-window recovery and polling corrections

The subsequent deterministic suite passed **247 tests**, with three unchanged
model integration tests deselected. Twelve added cases cover damaged/missing
pending-authoring records and explicit recovery, request-local validation reuse,
changed-asset rejection, serialized polling and recovery after a failed poll.
Nine cases failed before the fixes; the three corruption-rejection controls already
passed and protect integrity while introducing reuse. The page suite now has ten
behavioral tests. One lint-only conditional simplification and a timer guard that
skips pending reads were then checked with the affected page and validation tests;
final lint, Python/UI formatting and type checks passed. No inference or browser
walkthrough was repeated for these fixes.

A warm-cache snapshot of one synthetic 6,000×4,000 RGB16 project took about 0.50 s
and decoded the master three times before the change; one subsequent snapshot
took about 0.17 s and decoded it once. These single local observations are not
full-photo processing benchmarks. Immutable validation is reused only within one
read request, checking file identity, size, modification/change times, metadata
and manifests. The next request revalidates bytes; mutable drafts and write/approval
paths retain their checks. Memory retains at most one master and 128 revision
validation entries per request, and is released at its end. No persistent pixel
cache or weaker accepted-data contract was introduced.

Damaged pending authoring is reported in a readable page; explicit draft-replacing
restore preserves the raw pointer in recovery and retires unreadable authoring.
It does not silently approve, reconstruct or delete missing data. Historical real
backend, geometry and human acceptance limits above remain unchanged. The
[numbered offline use check](workflow.md#numbered-offline-use-check) is an instruction
for the user, not an observed human acceptance result.

## Bounded assisted review evidence

In the 2026-10-18 assisted-review run, synthetic public-operation contract checks
covered finite proposals, native review identity/crop integrity, a two-attempt shared
cycle budget, mandatory source comparison, early stops, unchanged-alpha no-progress, partial-lock/outside-support
preservation, immutable request/result/history reopen, interrupted reservation/resume
and real-process CLI writer contention. Model predictions in these assisted-review
tests were explicitly stubbed; this is not live assistant compliance or photographic
quality evidence. The full deterministic run also covered existing manual requests
and recovery contracts.

The full deterministic run for this assisted-review feature passed 263 tests, with
three unchanged model integration tests deselected. After the final narrow integrity
repair, all 32 affected assisted-review tests passed, along with lint, formatting and
source type checks. That final affected run was not a new full-suite run.

A live source-visible photographic defect/repair/human comparison and same-project
closed-assistant/disconnected-network manual correction remain pending. These
assisted-review runs did not include appearance effects. See
[the assisted procedure](assistant-workflow.md).

## Source-guided color-cleanup evidence — 2026-10-18

The full deterministic suite passed 283 tests with 3 unchanged real-model integrations
deselected, exit 0. It was followed by an actual-browser recovery correction: explicit
disable/zero no longer requires nonempty correction support. The affected effects/page
suite then passed 25 tests; this is affected renewal, not a fresh 284-test full run.
Additional regression checks covered selected-foreground identity in review manifests.
Ruff lint/format and source mypy passed after the recovery fix. These early checks do
not establish later correction or delivered-package results.

Application tests use real profiled RGB16 TIFF, alpha16 and support16 PNG reloads,
independent inverse-mixture sentinels, nonempty changed/opaque/protected/outside sets,
off/zero/no-compounding, exact saved partial RGB locks, stale alpha dependencies,
blocked acceptance/draft export, retained accepted exports, scoped rebuild and explicit
disable. CLI processes exercise effects and writer contention. Injected interrupted
state publication retains the complete effect revision for explicit restore. Source-only
cleanup calls no model; synthetic matte boundary stubs are not real-model evidence.

An actual in-app browser on a 6×4 synthetic source observed labelled default-OFF
controls, keyboard enable, source/result and same-alpha base selection, visible saved
revision/status changes, and keyboard disable after reopening the project with the
recovery fix. Empty support failed visibly instead of expanding scope. The accepted
base revision stayed separate. These observations do not establish human photographic
preference, accessibility conformance, closed-assistant operation or physically
network-disconnected usability. No private photograph or new model was accessed.


After RGB-lock and recipe-identity corrections, a fresh full deterministic suite
passed: **293 passed,
3 unchanged real-model integrations deselected**, exit 0. Ruff lint/format, source
mypy and pip dependency checks exited 0. Five review regressions first failed on
recipe review/accept/restore, same-alpha locks on full matte and scoped repair,
first/re-enabled outside-support locks and no-op before/after panels; an additional
prepared-lock compatibility regression also failed before its bounded repair.
Exact saved RGB/black exports now preserve the independently expected partial-lock
RGB [23559,33559,43559] and black [5890,8390,10890] at alpha16384. Changed guides,
matting settings and groups remain rejected until prepared and completed, while
recipe-only cleanup settings can be accepted/restored with exact consumed bytes.
Independent source-fidelity, architecture/simplicity and verification reviews covered
the corrections. No unchanged real-model or browser execution was repeated.


Independent verification identified a connected guard defect: a new RGB
lock matching the current selected corrected appearance was wrongly rejected outside
narrow alpha support because it was compared with base master RGB. Two actual repair
regressions failed first (unchanged and changed alpha), while a different historical
lock remained correctly rejected. The bounded shared guard correction passed **113
affected effects/repair/matte/recovery tests**, exit 0, plus Ruff lint/format
and source mypy exit 0. The earlier full 293-test result with 3 integrations
deselected remains earlier evidence;
this is affected renewal, not a fresh 296-test full run. Saved selected/corrected RGB and
alpha outside support, independent locked black exports, model-free repair replay,
source/master bytes and prior accepted exports are preserved. Stale base-to-base panels
are labelled and match their actual saved base layers; no differing historical RGB lock
can expand repair scope. No unchanged model or browser check was repeated.


## Protected inward shading validation — 2026-10-18

The settled deterministic suite passed **311 tests**, with three unchanged real-model
integrations deselected. Ruff lint/format, source mypy and installed dependency
checks passed. Earlier focused 78 tests passed before final added invalid-input,
mutable-protection and interrupted-shading cases; it is not substituted for the
settled full run. No unchanged model inference was rerun.

Independent arithmetic sentinels exercise partial A/W, ties-to-even and a
premature-shaded-foreground-rounding counterexample. Synthetic weight checks
cover nonempty bands, thin structures, partial alpha, explicit protection,
empty background and interior/outside support, with W independent of opacity.
Public operation tests cover separate saved RGB16/A16/W16 round trips, cleanup
independence, global opacity without weight rebuild/model calls and exact
lossless black output. Both effects enabled, local alpha repair, labelled
base comparisons, independent stale acceptance/export gates, bounded per-effect
rebuild and a fresh-process export pass together. Prior accepted export bytes
and source/master remain exact; protected W and outside-support W/RGB survive.

Existing manual viewer/server and shipped JavaScript handler tests exercise
0/12/24 identical native crops, explicit width/direction/protection inputs,
independent disable and dirty-authoring protection. Controlled DOM checks and
server pixels are not actual browser, keyboard usability or accessibility
acceptance. Invalid numeric/settings requests, mutable protection and interrupted
publication preserve current state; explicit restore retains accepted work.

Official metadata for the four unchanged NumPy/SciPy/Pillow/tifffile pins lists
no advisories at this bounded check; this does not clear unrelated dependencies.
No package, model, backend or licence change was introduced. Current APIs follow
[NumPy ties-to-even rounding](https://numpy.org/doc/stable/reference/generated/numpy.rint.html)
and [SciPy Euclidean distance](https://docs.scipy.org/doc/scipy/reference/generated/scipy.ndimage.distance_transform_edt.html).

Human same-crop photographic appearance/protection choices remain pending.
Reference-specific widths are not new-photo defaults. No private photographs
were inspected/uploaded and no fresh full-source dahlia outcome is claimed.
User RAW/third input, live assisted, closed-assistant manual, physical offline,
accessibility and regular-use acceptance obligations remain open.


Follow-up fixes passed **110 affected effects/viewer/page/review/repair tests**,
with lint/format/source typing also passing. The earlier full 311-test run remains
earlier evidence; this is not a new full 314-test run. Three new regressions and
the strengthened both-effects repair-and-rebuild journey cover first shading
enablement directly from locally authored saved-value guide protection, effective
historical/BASE/stale/loading labels bound to matching images, and nonempty
partial RGB locks inside/outside
repair support with independently derived decoded BASE pixels on both sides,
exact alpha and replay. The original first-use and page cases failed before
repair; the stronger both-effects journey passed the existing correct processing
behavior.
Categorical8 authored protection normalizes losslessly to separately saved
categorical16 without changing the scalar16 precision contract. No unchanged
model/dependency/full-suite rerun was needed. Human acceptance limits above remain.


## Combined workflow validation

The combined local workflow covers ingestion, selection, native matting, scoped
repair, recovery, assisted review and optional effects. **Representative photographic
and regular-use acceptance remain pending**. These recorded checks use the same
processing, dependency and model inputs as the protected-shading evidence above;
documentation corrections add no processing path.

On native ARM64 Python 3.12.14/macOS 26.5.2, with the pinned local caches and packages
in [provenance](model-provenance.md), the complete registered groups ran separately:

```sh
BLACKMASK_SAM_CACHE=/path/to/installed-sam BLACKMASK_VITMATTE_CACHE=/path/to/installed-vitmatte .venv/bin/python -m pytest -q -p no:cacheprovider -m "not integration"
BLACKMASK_SAM_CACHE=/path/to/installed-sam BLACKMASK_VITMATTE_CACHE=/path/to/installed-vitmatte .venv/bin/python -m pytest -q -p no:cacheprovider -m integration
```

The deterministic group passed **314 tests, 3 deselected**; the real CPU integration
group passed **3 tests, 314 deselected**, no skips, both exit 0. These establish
combined test correspondence after the earlier affected renewals, not photographic
quality. The integrations exercise SAM geometry/normalization/warm embedding reuse,
ViTMatte native pad/unpad and existing pinned setup without network access.
Earlier bounded-assisted-review evidence comprised a full 263-test run followed by
32 affected tests; color-cleanup evidence comprised a full 293-test run followed by
113 affected tests; protected-shading evidence comprised a full 311-test run followed
by 110 affected tests. These remain historical full/affected observations.
Prior lint/format/source typing and dependency evidence remains applicable because
its inputs are unchanged. The earlier MPS/native 1024 runs remain prior evidence;
they were not repeated for combined validation.

A separate fresh-process walkthrough copied the combined synthetic both-effects
repair/rebuild project without inference cache or exports. Both model constructors, network loading and
original-capture reads were blocked. Actual headless reopen, status, repair replay,
review, export and restore exited 0. Empty model caches stayed empty. Independently
decoded 6×4 RGB16/A16/W16 and opacity .12 reconstructed black pixels exactly; all
13 accepted export files matched the original fixture bytes. There were 16 partial
alpha samples and 8 nonzero W samples. Restore retained its synthetic accepted
pointer. Fixture approvals are test controls, never human photographic approval.
Installed help for all 11 documented commands exited 0. Review found that the manual
launch examples required an undocumented shell activation; they now use the explicit
`.venv/bin/blackmask` executable from the repository root. Actual open-help and
headless reopen passed in a fresh process with only system PATH and no VIRTUAL_ENV.
This CLI walkthrough does not establish a human keyboard/browser walkthrough or
physically offline use.

The following rows identify current computational coverage and remaining source
obligations. Test names refer to the shipped `tests/` suite. “Pending” cannot be
closed by a numerical pass or approval of source development.

| Acceptance check | Applicable evidence | Remaining obligation / owner |
| --- | --- | --- |
| Source integrity | `test_ingest.py`, `test_project.py`; operation/export preservation checks and saved-only reconstruction | Capture integrity checked on fixtures; human selects and retains pilot originals |
| RGB precision | RGB16 ramp, unsupported PNG16 rejection, real saved TIFF/mask reloads and independent export arithmetic | Human reviews selected RAW development; RGB8 inputs gain no captured precision |
| Input/orientation | Misnamed/rotated non-square tests; unchanged canonical ingest; bounded actual Kodak LibRaw receipt | User-selected RAW orientation and source/guide registration review |
| WB/profile | Invalid WB/profile tests, explicit assumptions and separate development gate; Kodak remains unapproved | Human WB/clipping/profile/development decision on local RAW |
| Model geometry | Current 3 integrations; prior actual separate CPU/MPS records and native 1024 geometry | Human photographic CPU/MPS quality/responsiveness; auto stays CPU |
| Known cores | Nonempty exact FG/BG assertions in guidance/matte/repair tests | Human verifies actual source-supported cores |
| Transparency/web | Unknown corridors, mixed-alpha and partial-lock tests | Native spider/web and dragonfly wing/detail review by human |
| Conflicts | Shared rasterizer, feather/core, directional and lock-contradiction rejection tests | Human resolves ambiguous source guidance; no automatic expansion |
| Tile boundaries | Hand-derived origins, positive coverage, pad/unpad; retained two actual 1024 tiles | Human native photographic seam inspection; statistic is insufficient |
| Repair/full rerun | Scoped-repair and both-effects journeys with nonempty outside/partial alpha/RGB locks, decoded exports and full-rerun preservation | Human approves defect/scope and resulting fragile detail |
| Repair replay | All three policies in the scoped-repair/restore/replay journey; fresh guarded saved-only combined repair replay | Computationally covered for fixtures; retain all pilot operands/dependencies |
| Stale/concurrent | Wrong identities, mutable inputs and real OS writer contention in operation/viewer/restore tests | Human follows visible busy/stale recovery in pilot |
| Bounded AI loop | `test_assisted_review.py` validates shared two-attempt cycle, early stops and immutable history | Actual assistant behavior and human comparison remain pending |
| Live AI defect | Public operation/proposal tests only | Human authorizes live image access, then confirms source-supported repair; no upload implied |
| Optional effects | Complete both-effects journey, independent scoped stale/rebuild gates, partial RGB locks and BASE pixels | Human same-alpha color/shading preference and explicit protection review |
| Alpha/opacity | Independent single-round sentinels and saved-only RGB16/A16/W16/p reconstruction | Exact arithmetic covered; photographic appearance remains human |
| Exports | Lossless reload/collision tests; all 13 saved-only export files match, straight viewing copies labelled | Human inspects editable handoff/native appearance; PNG8 is a convenience |
| Cache use | Current warm SAM integration, invalidation/device-generation/opacity zero-model tests | Representative cold/warm photo measurements pending; cache is not accepted-data storage |
| Interruption/disk | Deterministic reserve/publication faults; retained actual native-model post-tile SIGKILL/resume | Human pilot recovery; review-window interruption phase remains unverified, never relabelled post-tile |
| No-credit/offline | Local HTTP/page tests, prior real synthetic browser controls and guarded saved-only CLI | Human closes assistant, physically disconnects network and authors NEW guides/support/partial lock |
| Documentation | Actual installed help and fresh guarded CLI walkthrough; corrected current workflow/recovery docs | Fresh human source-to-export keyboard/status/recovery walkthrough without hidden context |

| Journey | Combined evidence | Remaining human evidence |
| --- | --- | --- |
| Ingest to export | `test_recorded_guides_matte_acceptance_and_saved_exports`; current integration geometry | Three separate photographic cases plus selected RAW; development/trimap/final choices |
| Repair/full rerun/restore/replay | `test_repair_roundtrip_replay_full_rerun_locks_and_restore`, all policies; fresh CLI replay | Source-backed defect/scope and human fragile-detail acceptance |
| Interrupt/resume/export | `test_resume.py`; actual native-model verified-tile SIGKILL -9, fresh reuse 1/infer 0 with accepted exports intact | Representative pilot recovery; no new combined-validation kill or inferred review-window phase |
| Offline authoring | Current viewer/page tests and prior real synthetic browser authoring | Same-project closed-assistant/physically offline NEW core/support/partial-lock correction and keyboard use |
| Live assisted to manual | Recorded synthetic bounded-cycle and continuation contracts | Authorized live source-visible repair/human compare followed by closed-assistant manual correction |
| Both effects/repair/rebuild/export | `test_both_effects_repair_independent_stale_rebuild_and_fresh_export`; guarded saved-only reproduction | Human appearance/protection on complete photographic sources; full-source dahlia unavailable |

### Resource and retention limits

The observed Mac is MacBookPro18,2, 10 physical CPU cores and 64 GiB memory. Free
space at combined-workflow preflight was 28,139,569,152 bytes; estimated bounded
pending writes were 250 MiB, checked in addition to the 10 GiB reserve. Measured logical file sizes
excluding symlinks were 1,065,483,744 bytes for the environment and 575,214,708 bytes
for the existing model-cache root. Logical bytes are not physical allocated disk.
No environment, source, accepted asset, model, cache, failed stage or evidence was deleted.

Earlier observed conditions remain separate: SAM synthetic 65×97 recorded .035s load,
.732s first stage and .025s warm embedding stage, peak RSS about 1.93GB including
separate MPS work. Native 1024 matting used two 1024×1024 tiles over 1025×1024, 3.49s
operation and 7,856,570,368-byte process peak RSS. CPU 69×41 repair in a 97×65
synthetic source took 4.21s including loading/validation, peak 514,703,360 bytes.
Native-model post-tile recovery observed peak 508,329,984 bytes. These are distinct
prior synthetic measurements, not full-photo throughput or current memory-pressure data.
The fresh 6×4 saved-only export CLI took .375s including process startup. The two
current pytest groups took 67.25s and 8.02s respectively; suite duration is not
seconds per photograph. Representative cold/warm full matte/repair/export timing,
OS memory pressure and photo-project disk growth remain unmeasured human-pilot work.

Retain durable source/contracts/reviews and exact computational proof; hold active
pilot inputs, earlier environments, failed/successful packages, caches/stages and
accepted dependencies until their consumers and independent backups are verified.
Uncertain external ownership/storage remains unknown. Retention review grants no
deletion permission and does not make ignored data a Git backup.

### Pending representative pilot

Use the [complete manual workflow](workflow.md), [bounded assisted procedure](assistant-workflow.md)
and [recovery instructions](troubleshooting.md), processing each photograph separately.
The human owns input selection, development/trimap/photographic decisions and the
regular-use decision. The existing Kodak test is bounded LibRaw evidence with
unresolved redistribution rights; it is neither the selected RAW pilot nor a
redistributable fixture. No private pixels were uploaded for this reconciliation.

1. Select local spider/prey/web, dragonfly and bee/flower or grasshopper originals,
   including a real RAW/DNG; record hashes and choose separate empty project roots.
   Preserve originals and existing accepted results. Choose CPU and verify existing
   model caches with `doctor`; check reserve plus actual estimated pending writes.
2. In a fresh session follow source development, named groups/unknown corridors,
   explicit trimap review, native matte and black/gray/white same-crop detail/seam
   review. Inspect the saved RGB16 master in a trusted full-precision viewer.
3. Record a concrete source-visible defect, permitted support/context and partial
   locks. Live assistant image access needs separate authority. Stop ambiguous or
   unimproved cycles, never degrade a good result to manufacture a defect. Human
   confirms matching before/after and base photographic acceptance.
4. If desired compare same-alpha cleanup and 0/12/24% shading on identical native
   crops with explicit per-photo width/protection. Exercise both-effect stale gates
   and bounded rebuild; human decides appearance. Missing full-source dahlia stays pending.
5. Close the assistant and physically disconnect application network after setup.
   In this same project author a NEW source-supported background core, support and
   saved partial-alpha/RGB lock through the viewer, without prebuilt masks/editor/
   scripts. Prepare, approve, repair, compare, explicitly accept, restore and resume.
   Record keyboard/status/errors and retained acceptance; automated local use does
   not establish this observation.
6. In a separately retained candidate observe actual interruption stage and fresh
   resume while prior accepted exports stay intact. Use a copied disposable project
   with cache absent and models unavailable to replay saved operands and reconstruct
   exact RGB16/A16/W16/p output; preserve the original project and caches.
7. Record actual dimensions, inferred/reused tiles, cold/warm conditions, stage
   times, process peak RSS, OS memory pressure and disk growth. Enable default GPU
   only after separate actual quality/responsiveness decisions. No invented threshold
   or CPU result substitutes for MPS quality acceptance.
8. Record unresolved observations and each human decision. Source-development
   approval, test passes and independent review cannot supply regular-use acceptance.


## Shadow fade verification

The settled deterministic suite passed **511 tests**, with **3 optional real-model
checks skipped**; Ruff lint/format and mypy passed. New tests cover the independent
scalar gain oracle, exact excluded/partial-alpha behavior, default-OFF optional
recipe combinations, present-null rejection, immutable/warm validation, replaced-area scope, upstream
recomputation, partial RGB locks through prepare/matte/repair, stale blocking,
writer/input races, low space and orphan recovery. A fresh process with the original
locator unavailable and network/inference boundaries forbidden reproduced saved
selected RGB and export. Exposure clipping stayed 1/1 on a full-white +2 EV pixel
under full fade. The preexisting encoded shading/alpha equation remains unchanged.
These checks do not exercise real model inference or establish photo quality.

A 1024×768 arithmetic RGB16 project using an explicit matting test double exercised
real fade save/export. The measured process peak RSS was **372,326,400 bytes**;
project files totaled **53,011,122 bytes** after its first export. The setup,
stub-matte, exposure, fade and export sequence took **2.50 seconds** on the test
host. These are one synthetic run's values, not full-photo throughput targets or
OS memory-pressure evidence. The existing reserve plus conservative pending-write
estimate remains required.

In the actual loopback browser, numeric and pointer rectangle authoring, native
softness, explicit partial-alpha protection, saved area replacement, amount/highlight
changes with a dirty area, exclusive fade-OFF/exposure-OFF, reset, reload, labelled
draft export and keyboard focus were observed. Dirty geometry survived amount/reset
and export; reload loaded saved geometry. A real second process holding the project
lock displayed busy state. An old viewed revision rejected adjustment; reload
recovered the working view. A candidate authorization rejection was resolved by
explicitly enabling candidate comparison. Automated page checks separately cover
brush coordinates, transition guards and saved/prepared state.

This is synthetic computational and browser evidence. It does not establish WCAG
conformance, disconnected-network human operation, a representative flower result,
human photographic preference or regular-use acceptance. Those remain separate
manual observations and decisions. No new model, dependency or download was needed.

## Background appearance verification

The complete deterministic suite passed **554 tests**, with **3 optional real-model
checks skipped** because explicitly installed model-cache selections were absent.
The 43 background checks cover independent scalar native-field/composition
expectations, legacy absence/defaults, exact inheritance, saved-file corruption
including warm caches, combined foreground effects, alpha repair/stale gates,
writer exclusion, low space, pointer interruption, newer-draft races, native crops,
Result/black/transparent export roles, collision refusal and fresh-process saved-only
reconstruction. Ruff, formatting and mypy passed. These are computational and
stub-matte checks, not new inference or photographic evidence. One independent
review found pending cleanup/shading controls were reset by background completion;
a shipped-page regression reproduced the loss, then passed after extending the
existing preservation snapshot. The full suite above passed after that correction.

A synthetic 2048×1536 native background took 0.443 seconds to generate, produced
18,874,368 pixel bytes (18,875,184 bytes in its TIFF) and reached process peak RSS
108,724,224 bytes, including imports. This measures generation/write only; it does
not establish full-photograph workflow timing or memory requirements.

Direct local browser observations on a generated 360×240 synthetic project
covered the explicit warm default, uniform tone save, warm variation save, pure
black save at unchanged 55%, new saved revision feedback, preservation of an
unsaved fade rectangle plus exposure/fade values, and mutually exclusive comparison
controls. After explicit authorization, the retained generated project also passed
native browser warm-background save, keyboard slider/numeric synchronization,
stale-view refusal, real competing-writer busy/recovery, explicit reload, saved
revision restore and labelled draft export checks. Pending cleanup/shading support,
protection, geometry and opacity values also survived background completion. Restore
recovered the saved uniform tone/zero variation; reload discarded an unsaved black
choice and restored the saved warm settings. Both actual draft exports reconstructed
from saved layers, with the accepted pointer unchanged. Fit/native zoom and crop/full
image transitions were observed. No new code defect or model call was needed.
These direct observations complement the automated HTTP/transaction checks.
Accessibility certification, real photographic appearance/banding, the representative
offline-use pilot and human acceptance remain separate and pending.

## Optional source-development review

Source-development approval is no longer a prerequisite for preparation, trimap
review, matting/repair, explicit effects or final-photo acceptance. The saved
Boolean and optional legacy CLI/API remain compatible. New projects start ready;
older empty projects marked review-needed reopen without a state rewrite. The
[source-appearance workflow](workflow.md#source-appearance) preserves saved lighting
and colours and permits appearance changes only when explicitly requested.

The complete deterministic suite passed **752 tests**, with **3 optional real-model
checks skipped** because model caches were not selected for those checks. Ruff lint
and formatting passed (42 Python files); mypy passed (20 source files). Regression
checks exercise both new and legacy initial state through preparation, explicit
trimap review, actual known-core matting, requested background effects and explicit
final acceptance while development approval remains false. They verify exact
source/master preservation, unchanged foreground RGB and alpha under the requested
background effect, refusal before trimap confirmation, and no automatic final
acceptance. Invalid initial statuses fail without rewriting state. Shipped-page
JavaScript checks exercise preparation without the removed development control
and preserve unrelated appearance values without submitting an effects operation.
All 73 local documentation links in the changed maintained guidance resolved.

One independent read-only review covered the connected processing gates, saved
state, CLI/API, UI and regression protection; no material improvements were
recommended. This is deterministic and source-review evidence, not new model
inference, direct browser observation or photographic acceptance. An already
running local server must be reopened to load the changed Python workflow; retain
pending edits before closing its page.

## Optional trimap confirmation

Trimap confirmation is now optional for both full matting and scoped repair.
Preparation, current source/draft identities, asset hashes, known cores, support
and saved-value locks remain enforced. Final photographic acceptance remains an
explicit separate action. The manual and assisted workflows, CLI help and packaged
page now explain how to continue directly to the masked photograph for review.
This supersedes the mandatory-trimap-review behavior recorded in earlier results.

Regression checks first failed at the former mandatory confirmation gate. The
updated workflows exercise known-core matting and requested background effects
without either development or trimap approval, preserving original/master RGB,
alpha and the separate accepted pointer. An actual HTTP journey exercises
unconfirmed matte, partial-value locks, scoped repair, acceptance, export, restore
and resume. Four interruption boundaries are covered with trimap confirmation
absent and present. Existing optional confirmations remain validated, copied and
hashed; an unconfirmed matte creates no approval receipt, including on effects
revisions. Stale prepared drafts are rejected with or without confirmation.

One independent read-only review traced connected saved-project consumers and
found no material improvements. Ruff lint/format and mypy passed; all 61 local
links in the changed maintained operating guidance resolved. The full suite passed
**758 tests**, with **3 optional model checks skipped**, exit 0. A focused run passed
157 tests and hit one busy-lock failure in
`test_background_action_failure_is_visible_and_next_action_succeeds` unrelated to
the removed gate; its three cases passed on isolated rerun. Status polling briefly
probes the project writer lock, so the observed contention is retained as a
limitation rather than attributed to trimap processing. No locking behavior was
changed in this increment.

These checks do not establish photographic quality or human acceptance, and no
real-model inference or direct browser session was run for this workflow change.
Reopen an existing review server to load the updated Python behavior, preserving
pending edits first. New mattes without an approval receipt require this updated
application; existing saved projects remain readable without migration.

## Requested Result v3 integrated with Fade into background

The settled current-main integration passed **1,552 tests**, with **3 optional
real-model checks skipped** for their explicit installed SAM/ViTMatte cache
prerequisites. The complete run exited 0 in 1,619.09 seconds with every candidate
input unchanged. Ruff lint and formatting passed (52 Python files); mypy passed
(25 source files). Earlier failed runs and their exact candidate bytes remain
separate evidence, including two symlink expectation failures and a library test
that needed an explicit editable selection. Those failures were corrected without
weakening the canonical symlink rejection or precision assertions.

Coverage includes compact manual defaults and independent variants in all three
modes; explicit final-assisted editable selection; complete native recovery
operands for active and OFF spatial records; effective opacity zero for absent or
disabled inward shading; old-version preservation; strict source/member/profile
validation; request-derived pair lookup before producers; absent or damaged child
refusal without repair; native-only retry; and intact pair reuse without rendering
or staging. Independent scalar series oracles retain the selected Fade target
behind the black diagnostic backdrop across differing output geometries. Six
fresh-process cases force rendering from saved assets after removing access to
the original project, original capture and earlier deliveries; separate copied
pair cases reconstruct from delivered native operands without the project.

All **31 profile-observed actual CLI children** were joined to their executable,
command, return code, raw outputs and actual loaded application paths. Each
reported all 41 locked metadata versions and actually loaded Pillow/core 13.0.0
with the expected native binary hash. Ten copied delivery manifests recorded the
required encoding pins. The same validators rejected four in-memory wrong
loaded-version, source-path, metadata-pin and manifest-pin copies. Three additional
mode-000 trace files were preserved unread: their command/parent/output identities
remain unknown, and they are outside those 31 joined PIDs. This is complete
evidence for the observed CLI scope, not uniform attestation of every Python
subprocess. Historical Pillow 12.3 evidence does not establish this runtime result.

One bounded synthetic in-app browser exercise covered keyboard export/reuse,
manual native/margins/series variants, both-folder status, retained unsaved effect
controls, accepted versus labelled draft output, and spatial ON/OFF defaults.
The renewed missing-child error names both recovery paths and refuses repair.
All 143 synthetic project files were restored unchanged after that fault; owned
browser tabs and loopback servers were closed. This does not establish human
usability or photographic acceptance.

A single 512 × 384 to 960 × 1,200 black-plus-spatial series observation measured
0.141919 seconds for rendering and 138,739,712 bytes whole-process peak RSS.
The separate processing estimate was 55,693,952 bytes, including a 6,912,000-byte
selected-target canvas. These scopes differ: the timing excludes imports and
geometry, RSS includes them, and the estimate is neither measured RSS nor a memory
reservation. Input hashes were unchanged. No general performance, photographic,
print, real-inference, installed-activation or publication acceptance is implied.

## Inspectable processing cache

The original cache contribution's full suite passed **1,682 tests**, with **3 optional
real-model checks skipped**, exit 0, in 1,563.51 seconds. All 54 captured Python
source and test inputs remained unchanged during that run. Self-review then found
three malformed ZIP envelopes whose exceptions escaped the shared cache parser.
A narrow correction rejected encrypted members and normalized damaged deflate
and unsupported-compression failures; **109 affected tests passed** afterward.
These historical results predate the stored/deflate-only policy and subsequent
bounded archive-reader corrections, so they do not establish current reader behavior.

The current reader accepts stored and deflated caches, including mixed archives.
BZIP2, LZMA and other unsupported methods remain protected recomputation misses,
as specified in the [file contract](file-contract.md#inspecting-and-clearing-processing-cache).
For the final reader inputs, **316 affected tests passed** in each of the source,
extracted-wheel and extracted-sdist runs, with **1 real-model check explicitly
deselected in each run**. These runs used Python 3.12.14. Earlier Python 3.12
reader selection was checked through source-derived simulations; no older
interpreter was executed. Ruff lint and formatting passed for all 54 Python files;
mypy passed for all 25 source files. No new full-suite run is claimed for the later
reader corrections.

Real-file cases cover exclusive single-name publication, corrupt-entry retention,
arrival and durability failures, bounded array headers, old hard links, read-only
inspection, exact confirmation, writer contention, historical completion and
authoring, configured-library validation, and partial clearing after late context
changes. Deliberate faults demonstrate sensitivity to clobbering publication,
stale link metadata, current-only history validation, missing library context,
blanket authoring rejection and omission of later context checks.

The combined configured-library journey uses a 96 × 64 synthetic RGB16 image,
protected partial alpha, successive inward-shading opacities, equivalent-result
reuse, distinct selected/working/accepted revisions, native gallery and focused
comparison, all three delivery modes and editable companions. It preserves the
original, sidecar, synthetic shared-model placeholders, saved operands, presets,
deliveries and failed stages through explicit cache clearing. A fresh child forces
reconstruction of all three deliveries from saved assets and frozen settings,
without a reachable original project or selected model path. Separate combined
cases exercise import, completed-matte and gallery interruption/recovery.

The original full run recorded 434 child processes: 324 Python and 110 Node processes.
Readable Python attestations matched the captured application paths and hashes,
all 41 locked versions and loaded Pillow/core 13.0.0 where applicable. Six
deliberately killed Python children have no final attestation; three mode-000
attestations remain unread. Their commands and exits are retained, but their
loaded modules are not inferred. Node commands and exits are separate JavaScript
evidence. These checks do not establish real-model, photographic, print,
accessibility or human usability acceptance.

## Background pattern

The Background pattern regression checks exercise deterministic seed/shape
generation, native RGB16 field binding, exclusive Apply, preservation of the
Lit backdrop fade target, revision inheritance and restore, and refusal of
tampered saved and editable operands. Independent scalar replay matches the
native editable TIFF. Add margins and Match series tests compare the actual
RGB8 layout preview to the delivered PNG at equal dimensions. Unit-scale and
reduced Match series cases exercise native sample coordinates outside the frame.
HTTP and shipped-page tests cover working revision binding, keyboard-entered
fractions, proposal cancellation, delayed replies, saved-only OFF, and
read-only Result comparison. The documented request was applied to a synthetic
96×64 candidate.

Independent review identified two defects. Add margins preview now supplies
implicit black to Base backdrop fade on legacy projects with an active
pattern. Canvas placement, rotation and hit testing now agree on the native
pixel centre at high zoom. Both defects were reproduced by new regression tests,
fixed, rerun and independently rechecked.

The first broad run exposed a compatibility problem in the older encoding
checks. Background pattern now uses a separate visibility predicate and retains
the single-argument background dither helper. The five affected framing and
comparison cases passed after the correction. The five standalone storage cases
install their own macOS sandbox. Their tool-sandbox run could not start the
nested profile, so they ran separately with their own read and network
restrictions active and passed.

Final verification on Python 3.12.14 and macOS ARM64 covered all 2,927 collected
cases. Four isolated groups passed 2,914 tests, with eight optional browser,
model and live-photo cases skipped for their prerequisites. The separately
isolated storage run passed five more tests, for 2,919 passes in total. All five
processes exited zero. Ruff lint and format checks passed across the application
and tests, and mypy passed on 36 source files.

The real browser runner selects the Background pattern journey in
`tests/test_lifecycle_browser.py`. The isolated hash-locked Python package target
was unavailable for this change. The installed Playwright 1.62.1 Node driver
and Chrome 158.0.8127.37 exercised the same packaged page and real loopback
handlers on a synthetic project. The keyboard path generated, advanced and
cancelled a proposal, selected a new proposal, edited and previewed it, applied
it, compared the pattern OFF, and reopened the saved settings. The application
requested 34 loopback resources, reported no page errors, and refreshed the
gallery. Chrome's sandbox was enabled in this run. This is direct browser
evidence for the new controls. The locked Python runner's separate confinement
checks were outside this run.

A separate synthetic 480×640 subject was rendered at native scale on
`#070707` with 55% base variation. The comparison used pattern OFF, Neutral gray
at 16%, and Cool charcoal at 28%, all with the same Mixed geometry. The native
TIFF matched saved Result, with identical alpha and opaque subject samples
across variants. The RGB8 exports and gallery displayed the broad low-contrast
bands and soft transitions. RGB8 views and JPEGs remain approximate, and
synthetic imagery cannot establish the photographic result for a specific photo.

### Irregularity and Abstract contours

The focused checks preserve the original v1 field byte for byte at zero
Irregularity. They exercise deterministic v2 sampling across crops, different
seeds, neutral and signed tonal areas, saved weight reuse, algorithm validation,
and editable native, Add margins and Match series delivery. The Lit backdrop
cases preserve opaque subject samples and independent diagnostic exports.

The relevant suite covered 803 passing tests and two optional Python browser
cases skipped. The geometry group passed 326 tests and exited zero. The initial
integration group produced 476 passes, two skips and one failure. A CLI child
imported the main checkout through the shared Python environment and failed the
source identity assertion. Six subprocess cases, including that one, passed
with this worktree bound in `PYTHONPATH`. Ruff, mypy, five local links and the
maintained request example passed their checks.

Independent implementation review and Chrome reproduced an extra tone selector
on the contour shape. Chrome 158.0.8127.37 verified that the fixed control is
hidden for Abstract contours and visible for a wave. The same synthetic loopback
journey exercised fractional Irregularity, Abstract Generate and Next variation,
shape edits, Preview, Apply, Compare pattern OFF and reopening saved values.
Chrome reported no page errors. This installed-browser check supplements the
optional locked Python browser lane.

A synthetic 480×640 subject compared Mixed at 0% and 80% Irregularity, and
Abstract seeds 17 and 18. All four samples shared 42% Strength and the Cool
charcoal palette. The rendered samples preserved opaque RGB16 and showed
changes in the exposed background. An eight-shape, 2,048×64 strip used
20,978,224 peak traced allocation bytes against a 25,165,824-byte scratch
allowance in that measurement. The synthetic appearance check supplies no
photographic acceptance for a specific photo.

## Mist

The synthetic checks compare the deterministic field with an independent scalar
oracle and verify exact bypasses and locked partial alpha. Saved revision tests
exercise edited recipe drafts, protection changes, reuse, recovery and acceptance
preservation. Detached replay uses the four native editable Mist members and
compares reconstructed native, Add margins and Match series pixels against their
delivered TIFFs. The no-Mist v5 native, margin and series deliveries generated
from the pre-Mist checkout reused their original directories and file bytes.

The packaged viewer opened a 360 × 240 synthetic project in the in-app browser.
Keyboard operation changed density and authored a feathered numeric rectangle.
Apply, Compare Mist OFF and a browser reload showed the saved settings and shape.
The browser saved a 386 × 258 Add margins draft and a native editable companion.
File readback verified the exact native rectangle and four Mist operand hashes.
The prior revision remained accepted. The separate installed Playwright lane
was unavailable. The browser and fixture used the local viewer only.

Measured application timings used a 3072 × 4080 synthetic native project with
three feathered rectangles and one feathered stroke. Peak RSS includes the
Python process and surrounding I/O and validation. Disk admission and rejection
are tested separately from these physical measurements.

| Operation | Elapsed | Peak RSS |
| --- | ---: | ---: |
| Apply Mist | 13.24 s | 3.47 GiB |
| Add a hard lock and rebuild clearance during Prepare | 8.55 s | 1.86 GiB |
| 1536 × 2048 Match series with editable companion | 18.97 s | 1.82 GiB |

Photographic evaluation of charcoal mist and feathered detail on a real image
remains for a separately authorized local copy and human review.

### Vapor style

Synthetic coverage includes fixed scalar v1 samples at native and minified
footprints, an off-center rotation, a closed request, style switching and
restore, an invalid disabled algorithm binding, and detached RGB16 replay
for Native, Add margins and Match series. Editable delivery tests cover Vapor
OFF, zero strength, Lit backdrop and hard clearance at partial alpha in
minified Match series. A 1% opacity change in the test process failed both
fixed-sample cases.

The repository suite reported 2,822 passed, 7 skipped and 5 failures applying
a nested macOS sandbox. All five passed outside the shell sandbox with their
own sandbox enabled. The five cases added after suite collection passed in
focused runs. Ruff lint and formatting, mypy and Git whitespace checks passed.

Headless Chrome on a synthetic local project exercised pointer placement,
numeric focus entry, Apply, Compare Mist OFF, reopen and native editable draft
export. Reload disconnected one in-flight image request. The saved settings
were visible after reload, and the browser-initiated export contained all four
Mist operands.

A local copy of a real 3072 × 4080 flower project used its existing matte,
applied Vapor, and exported a native editable draft. Verification matched
foreground, alpha and hard protection bindings to the base, reproduced the
exported RGB16 result using the saved Mist operands and confirmed exact incoming
RGB16 in the sampled focal crop and fully cleared pixels. The demonstration
also used the base's existing Fade into background. Its haze was smoother and
the stem easier to see than in the reference. Photographic acceptance remains
with the photographer.

Vapor pattern 2 adds independently calculated native and minified density
samples, legacy revision restore, and editable replay for native and both
framed modes, including with Lit backdrop. In a real-photo comparison, the
Vapor result retained the exact matte and stem fade maps from the edited Mist
draft. The sampled focal crop matched in RGB16. The fitted RGB8 previews
differed by 0.15 code values per channel on average.

## Lit backdrop fade target

Synthetic fixtures check exact RGB16 convergence to a nonuniform lit backdrop
for full fade at partial and opaque alpha. The same fixtures cover protected
and partially faded samples. Independent scalar Match series checks exercise
identity, resized and reduced-preview sampling for both saved targets.
Native viewer checks cover saved target recovery, a late Apply response,
the independent OFF comparisons and the Base target in diagnostics.

Detached replay compares native, Add margins and Match series TIFFs against
their editable operands, with and without Mist. Rehashed substitute settings
or backdrop/light operands must fail delivery reuse. The V1 checkout produced
six Base backdrop v5/v6 deliveries across the three modes. The follow-up
checkout reused those folders and editable companions byte for byte.

## Spatial-light Cloud

The [Cloud unit checks](../tests/test_cloud.py) use independent linear-sRGB
oracles for literal Black, custom colour, optical averaging, partial clearance
and combined sampling support. [Work-bound checks](../tests/test_cloud_limits.py)
exercise an extreme-aspect Match series frame, skip zero-density distant
exterior and reject oversized visible support before evaluating source tiles.
[Saved-project checks](../tests/test_cloud_project.py) cover Apply, Disable,
restore, interrupted repair, inheritance and Cloud's independence from
Background pattern and Mist. [Detached delivery checks](../tests/test_cloud_delivery.py)
exercise native, Add margins and Match series, including exact native replay
and the separately bound categorical hard-protection bitmap.

The pinned pre-Cloud reader opened legacy revisions and rejected active and
disabled schema-3 revisions. Its export validator accepted a legacy editable
delivery and rejected a Cloud delivery as a legacy inventory.

Installed Chrome 158.0.8127.37 exercised the packaged loopback page on a
synthetic project using DevTools. The run entered an incomplete hex value by
keyboard, applied a custom tint with pointer placement, compared Cloud OFF,
disabled and re-enabled the effect, reloaded saved settings and exported
editable RGB16. The export matched a fresh render of the saved revision and
the accepted revision was preserved. A dedicated macOS sandbox denied outbound
network and writes outside the test directory. This synthetic run used the
outer sandbox in place of Chrome's inner sandbox. The optional Python browser
runner requires a separately installed Playwright target.

A 3072 × 4080 saved project reproduced its approved trial raster exactly, also
after headless reopen. The 3352 × 4256 Add margins export preserved the full
native rectangle and replayed exactly. Observed macOS ARM64 timings were about
44 s for Apply, 42 s for native editable export and 34 s for Add margins with
the native companion already present. Peak process RSS was about 3.5 GiB,
2.6 GiB and 2.7 GiB respectively. Timing and memory vary by project and output.
Human photographic acceptance is a separate step.
