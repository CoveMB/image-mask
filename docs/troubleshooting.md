# Photo project recovery

- **Missing profile:** explicitly assume sRGB only when correct, or supply a trusted
  sRGB TIFF. An assumption never overrides an incompatible embedded high-depth ICC.
- **Unsupported profile/compression/RGB16 PNG:** export a single-page contiguous
  uncompressed RGB16 sRGB TIFF through a trusted full-precision application. The importer
  recognizes a conservative canonical ICC representation; an sRGB name alone is
  insufficient. Do not convert high-depth data through Pillow RGB8.
- **Multi-frame PNG/MPO or multi-image JPEG (including Ultra HDR gain maps):**
  rejected by default. For a supported SDR-base gain-map JPEG, explicitly add
  `--jpeg-sdr-primary` to `open` or `import` to use its ordinary SDR image. The
  original remains intact; the gain map is not decoded and HDR brightness is omitted.
  Other multi-image formats remain unsupported. Export a single-image SDR JPEG/PNG8
  or trusted uncompressed sRGB RGB16 TIFF when needed. See the
  [SDR-primary import contract](file-contract.md#explicit-sdr-primary-jpeg-import).
- **Camera white balance multipliers unavailable:** supported RGB DNGs can use
  their stored `AsShotWhiteXY` and calibration profiles automatically, without
  substituting daylight. The error means the reader's multipliers are unavailable
  and no supported white-point fallback succeeded; it does not establish that the
  capture is corrupt. An accompanying metadata diagnostic identifies malformed or
  unsupported inputs. Explicitly choose a daylight preview or supply a trusted
  developed TIFF when needed. See the [supported fallback and saved provenance](file-contract.md#raw-as-shot-white-balance).
- **Busy:** let the existing writer finish or inspect its status. A dead process
  releases flock automatically. Never delete/recreate the lock while writers run.
- **Low disk:** move the new project to storage with 10 GiB reserve plus pending
  writes; arrange storage yourself. No automatic deletion is performed.
- **Interrupted/incomplete creation:** retain the capture and diagnostic project.
  No state means no published usable project; no incomplete master can be approved.
  Create at a new empty location. Inspect retained files before any separately
  authorized cleanup. Initial creation cannot resume. Restore is available only for
  existing valid projects with a saved revision.
- **Failed approval:** reopen the project and inspect its actual state. Before
  atomic replacement, failure preserves old state. After replacement, the update
  may be visible even if a later directory sync fails; never infer success/failure
  solely from the CLI exit. Reopen validates assets and actual acceptance state.
- **Stale identity/corrupt master:** do not bypass validation.
  Restore an independently retained correct copy or create a fresh project from
  the unchanged capture; human acceptance never follows from restore. Scoped alpha repair does not repair corrupt master/project data.
- **Moved capture:** reopen uses retained master; locate the original by SHA-256
  before future source-dependent recomputation. Same filename is insufficient.

The [local review window](workflow.md) supports the manual workflow; [bounded assisted review](assistant-workflow.md) uses the same local operations.
Live photographic defect/repair acceptance remains pending. Processing works offline
after explicit package/model setup. Preserve independent backups; ignored local data is not Git backup.

A publication collision means another tool/editor created a project asset while ingestion ran. Its bytes are preserved. Keep the incomplete project for inspection and choose a new empty destination. Do not delete an arriving file to force publication.


## Preparation recovery

- **Missing/corrupt SAM:** inference never downloads. Inspect the explicit cache;
  retain mismatched files for diagnosis and select a new empty cache for a separately
  authorized setup. Do not replace weights/configs with same-name alternatives.
- **Stale request:** from the repository root, run `.venv/bin/blackmask open --headless --project /path/to/project`
  to obtain actual master/base/draft digest. Finish external
  edits, inspect source/trimap intent, and submit a fresh request. Newer text remains
  untouched. Typed edits already published need not be submitted again.
- **FG/BG/lock/core-support conflict:** resolve the typed assertions from the source.
  No last-layer overwrite or automatic shrinking of protection occurs. Remove a
  lock explicitly before changing its binding. A new prepare-only project has no
  saved alpha to lock.
- **Interrupted/failed prepare:** reopen actual state. The prior working revision
  remains authoritative until state advances. `.prepare-*` or a complete orphan is
  not accepted/working solely because it exists. Inspect retained diagnostics;
  retry with current identities. Preparation cannot resume; saved revisions can be restored. No automatic cleanup.
  A failed pointer write may leave effective root guides updated; inspect them.
- **MPS failure:** retry explicitly with recipe device `cpu`, preserving geometry.
  Auto remains CPU; upstream implicit MPS fallback must be disabled. One synthetic
  successful MPS smoke is not photographic or regular-use acceptance.
- **Prepared revision rejected by accept:** expected. Run native matting first;
  preparation never substitutes for a final result. Trimap confirmation is optional.


## Native matte and export recovery

- **Result gallery pending:** read `--config FILE status PROJECT`, resolve the reported
  storage/collision problem, then use `--config FILE preview repair PROJECT` or the
  viewer's Repair latest Result preview button. Repair uses saved layers without models or
  the original. Unknown files and failed temporaries remain preserved. Native work
  and actual acceptance survive a later JPEG failure.
- **A legacy gallery name is too long.** Status reports how many bytes the filename
  requires and how many the filesystem allows. Preserve the frozen name and existing
  result. Named photos use a per-photo `current.jpg`. A reviewed copy can be tested
  in a separate Library using the [migration workflow](library.md#rehearsing-a-collection-migration).
- **A named final is missing from Results Preview.** Open its project and use
  `blackmask --config FILE preview finals-repair PROJECT` with the project's Library
  configuration to republish its registered PNG from the verified delivery. The
  photo's featured JPEG has its own repair command.
- **Gallery acceptance warning:** conservative Draft can remain after uncertain state
  sync or failed promotion. Inspect actual pointers and repair explicitly; a receipt
  or filename never grants photographic acceptance.

- **Trimap approval missing/stale:** a missing approval does not block matting or
  repair. A supplied stale/corrupt record is rejected rather than silently used.
  Preserve it, finish typed edits and prepare a new revision; confirmation of the
  new trimap is optional. A morphology proposal never counts as known guide values.
- **ViTMatte missing/corrupt or still using Small:** preserve the old cache, run
  [explicit Base setup and preflight](matting.md#explicit-model-setup) in a new
  directory after authorization, then select that directory. Local inference verifies
  the exact Base checkpoint and configs.
- **MPS/non-finite failure:** explicit MPS fails visibly; retry a newly prepared and
  reviewed CPU request with identical geometry. Auto stays CPU. No resolution reduction.
- **Interrupted matte:** reopen state; accepted layers remain separate and usable.
  `.matte-*` and complete orphans are not pointer authority. Use `status` then `resume --operation` as described below; stale input requires
  a fresh current reviewed request.
- **Final acceptance rejected:** require current complete matte and unchanged drafts,
  master/development and saved review assets. Prepared-only state never qualifies.
- **Export collision:** keep the prior delivery. An intact matching delivery
  reuses its saved output without final composition or staging. Different bytes,
  malformed metadata or an incomplete directory fail without overwrite. Export an
  unaccepted revision explicitly with `--revision ... --draft`.
- **Missing black, transparent or editing layers:** default export contains the
  Result TIFF/PNG pair and compact text files. Select the independent variant
  controls or repeat `--variant black`, `--variant transparent`, `--variant editable`.
  Editable adds native layers to native output, or a separate native companion
  with explicit margins/series settings. Keep both folders. A completed primary
  whose native companion is missing or damaged fails without recreating it; retain
  available files and recover the intact pair. Native PNG8 retains the
  TIFF's full dimensions but has reduced colour precision.
- **Earlier export format:** retain its existing path and files. Current export
  uses a new versioned identity, with no legacy lookup, recreation or migration.


## Framed export recovery

- **No saved preset:** zeros are the default; use Save margins only when you want
  to retain a layout. Reset is local until saved. Native exports ignore the preset.
- **Invalid, foreign or symlinked framing.json:** preserve the file for explicit
  recovery. Do not overwrite it automatically. Native work and explicit valid
  preview/export margins remain usable; Save stays disabled until resolved.
- **Stale preset:** another client saved first. Your fields remain visible. Note
  any desired values, use Reload saved margins, then reapply your changes and save.
- **Durability unconfirmed:** replacement may already be visible. Keep your edits,
  use Reload saved margins to inspect the actual file, and retry only after resolving
  the storage error. The application does not promise rollback after replacement.
- **Preview busy, stale or unavailable:** wait for the current preview, choose a
  complete saved revision, then Preview framing again. Unsaved effect controls do
  not appear until their own operation is applied. Fields and the prior image remain
  available; an old image is labelled stale and cannot author guides.

- **Invalid or excessive margins:** use four nonnegative integer pixel counts in
  left/right/top/bottom order. Each output axis is limited to 32768 pixels and the
  total to 100,000,000 pixels. Reduce margins; the application does not resize the
  native photograph to fit. `--framed-transparent` requires explicit `--margins`
  or `--series-preset`.
- **Visible edge bands:** margins repeat the saved backdrop's nearest edge and
  corner colours. Reduce margins or review a different saved backdrop; foreground
  detail is never stretched into the added area.
- **Busy, low space or stale inputs:** finish the competing write, provide room
  above the existing 10 GiB reserve and operation budget, or reopen the saved
  project before retrying. Stale enabled effects need their existing explicit
  rebuild/disable workflow. Framing cannot bypass it.
- **Delivery collision:** preserve the existing directory. Missing, different,
  extra, symlinked or directory members prevent reuse. Do not repair a delivery by
  overwriting individual files. A changed revision, geometry or requested variant
  has a different presentation identity; identical retries validate exact files.
- **Publication durability unconfirmed:** a complete directory may already be
  visible after exclusive rename when the parent-directory sync fails. Preserve
  it and retry the identical export to validate and sync it. An error before
  publication leaves the prior delivery intact and retains a `.export-*` stage.
  Failed stages are diagnostic evidence, not accepted results, and remain preserved.
  A normal intact retry creates no stage. If an identical destination appears
  during fresh work, only that attempt's verified duplicate stage may be removed
  after the existing delivery validates and its parent-directory sync succeeds. Earlier
  stages are retained. If duplicate cleanup fails, the error identifies the durable
  delivery and the remaining stage; partially removed stage files may be incomplete.

## Repair and restore recovery

- For ordinary repair, use the current prepared revision's returned support asset.
  Use its exact returned absolute path or project-relative equivalent. Prepare
  edited guidance first, then submit repair without repeated
  guide edits. An unrelated or symlinked support file is rejected.
- Changed confirmed cores need full-strength support. For a prepared repair,
  revise support inside the authorized scope. **Refine edge** assigns full
  strength to changed cores within the unlocked marks. Use typed guide edits and
  preparation to correct a genuinely erroneous core. Trimap confirmation is optional.
  Never expand scope or remove locks merely to make a request pass.
- Stale draft/reference/parent errors preserve newer text and final acceptance.
  Inspect actual state before a new operation. Failed temporary revisions and
  cache work are retained; there is no automatic cleanup. Use the supported resume command for unchanged inputs.
- **Refine edge** previews expire when their inputs change or the review window
  closes. Redraw or preview again against the current source before Apply. If an
  interrupted Apply left a complete repair in the revision list, inspect it and
  use **Restore working inputs** to select it. See the [saved repair contract](file-contract.md#saved-scoped-repairs-and-restore).
- If **Stronger** leaves a visible gap filled, check it on Source at **Native
  1:1** and mark it with **Background gap** if you can see that it is empty.
  Use a radius of 0 for one pixel. Keep both guide types inside the writable
  area and clear of saved locks. A gap mark that crosses confirmed foreground
  or a **Protect tip** mark is rejected. If a brush ends midway through a soft
  falloff, edit the selection and span the full transition with the repair area.
- `replay --revision` verifies saved repair operands without models or cache.
  Missing or modified immutable operands/dependencies are errors; restore from
  your independent backup, never regenerate accepted operands with a model.
- Restore rejects unsaved draft text by default. Explicit `--replace-drafts`
  retains old bytes, including malformed current TOML/JSON, in the returned
  `recovery/restore-*/` directory. Saved target drafts and immutable master/source/
  state/revisions must still validate. On failure,
  final acceptance is unchanged but working drafts may be partly restored.
  Preserve that recovery directory, inspect its request and saved files, then
  explicitly restore a validated revision or recover your text. Restoring a
  revision does not accept it; final photographic acceptance is separate.


## Resume interrupted matte or repair

```sh
.venv/bin/blackmask status /path/to/project
.venv/bin/blackmask resume /path/to/project --operation ACTUAL_RETURNED_OPERATION_ID --model-cache /path/to/installed-vitmatte
```

`status` reports the saved working/accepted pointers, `writer_busy`, and retained
operation IDs with their progress and errors. It returns without waiting for the
writer. A saved `running` operation with no active writer is reported as `failed`,
with interruption-recovery guidance. `stale` means the saved inputs/dependencies
no longer match: finish current edits, prepare and review them, then start a new
request. Resume never replaces edited drafts or infers acceptance. Older completed
operations become stale when their working parent changes; those records preserve
history rather than indicate damage.

Resume verifies original request, source/master records, draft snapshots,
any supplied trimap approval and all consumed immutable support/lock/parent dependencies.
Completed tiles avoid repeat inference. A verified complete output stage or
published orphan can finish publication without loading a model. Incomplete or
invalid stages remain retained; incomplete/unknown tile entries are misses.
A backend change starts a new whole tile generation; predictions from different
devices never mix. A changed model/package/preprocess identity misses affected
cache entries. No original, accepted revision, export, failed stage or cache file
is automatically deleted.

The saved master supports resume even if the capture moved. If supplying
`--source /path/to/moved-capture`, its SHA-256 must match the original record;
resume does not rewrite the source locator. Keep independent originals/backups.
Space checks reserve 10 GiB plus conservative pending writes. On low disk,
arrange storage then retry; never fill the disk to test recovery. Preparation and
initial project creation do not resume. All calculations still require human
photographic review and explicit final acceptance.


## Local review window

Keep the foreground `blackmask open` terminal running. If browser launch fails, open
its printed local URL; keep the URL private. A server restart uses a new port and
capability: use its new printed URL. Reloading the original launch URL retains access.
Use `--headless` for JSON-only automation. No browser or assistant is needed for the
existing CLI commands; another terminal shares the same project lock.

Busy means another writer is active; comparisons/status remain readable. Do not
remove the writer lock file. Wait or stop the owning foreground process, then reopen
and inspect recovery. A visible stale authoring identity means reload current inputs
before saving. Existing source/revisions/accepted exports and failed stages remain
preserved; no automatic cleanup runs.

A malformed recipe/guide draft is shown as a draft error. Select a validated saved
revision and explicitly enable draft replacement to preserve the exact broken bytes
in recovery before restore. Saved pending authoring stays retained; load an
unconsumed stale batch with **Load retained pending guides for review**, recheck it
against source and save/prepare. Do not assume its former scope or lock binding is
still appropriate. Native coordinate boxes must be nonempty and half-open; support
must cover changed cores at full strength. See [manual workflow](workflow.md).


A malformed `viewer-draft.json` pointer or missing/damaged retained authoring record
is shown as a draft error while the review page remains available. Approvals and
processing reject these unresolved edits. Choose a valid **Restore saved revision**,
check **Preserve current draft bytes in recovery, then replace drafts**, and choose
**Restore working inputs (acceptance unchanged)**. The CLI equivalent is
`.venv/bin/blackmask restore /path/to/project --revision rev-NNN --replace-drafts`
from the repository root.
Recovery retains the exact old pointer bytes under `recovery/restore-*/`; the active
pointer is marked unreadable and retired. Existing request records are preserved.
This recovers saved inputs, not missing accepted dependencies; use an independent
backup for those. Reinspect the restored inputs before processing or accepting.


## Appearance control recovery

Use the effect's maintained workflow for its own draft and recovery controls:

- [Local sharpening](workflow.md#local-sharpening): stale alpha needs a reviewed
  area rebuild or **Reset Local sharpening**; stale settings need the main
  **Reload saved inputs** before retrying.
- [Local tone curve](workflow.md#local-tone-curve): an enabled curve with stale
  alpha needs **Apply / replace tone curve area** or **Disable tone curve**.
  Reload stale point and area drafts separately. For an invalid point, enter
  both coordinates in 0.01% steps and check that the outputs increase with the
  inputs. For an empty selection, cover positive alpha outside hard protection.
  Restore a complete saved revision through
  [Repair and restore recovery](#repair-and-restore-recovery). The earlier
  accepted result remains available while the working curve is stale.
- [Local texture](workflow.md#local-texture) reports when the saved alpha differs.
  Use **Apply / replace texture area** to rebind it, or **Disable texture** to
  recover the current candidate without Texture. Settings-only Apply needs a
  matching alpha even after Disable. Reload area and settings drafts separately
  if their bound inputs changed.
- [Fade into background and local fade reduction](workflow.md#fade-into-background):
  reload stale shape drafts before Apply. Rebuild or disable a stale effect;
  reduction cannot refresh its alpha dependency. Each reduction target retains
  its own draft and **Cancel / reload saved reduction** action.
  If an edge still stands out against Background light, compare the saved light
  OFF. For a fade into the displayed glow, select **Lit backdrop**, apply and
  check effective fade strength, protection and local reduction at that edge.
- [Appearance recipes](workflow.md#reuse-appearance-settings): loading settings
  does not apply effects. Reload remaining settings after each effect Apply;
  area drafts have separate bindings. The layout's **Undo import** is available
  only while its bound target and controls remain unchanged.
- [Background light](workflow.md#background-light): use **Reload saved light**
  after a stale draft; **Turn light OFF** preserves pending controls.
  Keep the separate light field/settings and native companion for editable recovery.

These controls do not replace final-photo acceptance. For interrupted publication,
inspect actual saved state and retain failed stages before using ordinary Restore.

## Shadow fade recovery

An empty enabled selection needs nonzero support over nonzero alpha outside
protection. Use Apply shapes, then **Apply / replace fade area**; amount-only
requires a saved area. Changes to Softness/geometry need an area rebuild.
If a replacement removes old regions, its scope must include both old and new
support; viewer whole-adjustment actions use full-image scope.

STALE fade means alpha changed. Rebuild its area or **Reset Shadow fade**;
amount/preserve-only edits cannot refresh alpha. Other stale effects retain their
own recovery requirement. BASE disables all optional effects while stale and
acceptance/export remains blocked. Earlier accepted revisions stay retained.
Reset preserves the saved area and unsaved browser area edits. Reload explicitly
discards unsaved area edits and restores saved geometry/settings. Busy/stale-view
errors save no replacement; wait for the writer, reload and recheck the current view.

Clipping warnings belong to exposure before fade. Strong fade can darken displayed
white while exposure still reports clipping; this is expected. Full highlight
preservation does not guarantee fine-detail protection. If the result is too dark,
reduce Amount, raise Preserve highlights, add explicit Protect shapes or reset fade.
A pointer failure may leave a complete orphan revision; inspect actual working and
accepted pointers and use existing explicit restore/retry. Do not delete dependencies
or strip new effect records for use in an older binary.

## Background appearance recovery

For fixed-size delivery problems, see [series recovery](#series-framing-recovery).

If controls differ from the image, they are unsaved: **Apply background** and wait
for the new saved revision, or **Reload saved inputs** to discard the control draft.
Load the current working revision first. Background requires an accepted base or
explicit candidate comparison, and cannot consume pending matting guidance.
Changed background in an edited recipe blocks unrelated processing until an
explicit background operation or restore resolves it. Saved foreground-effect
staleness still requires each effect's own rebuild/disable; a background change
cannot clear it. Pure black with nonzero variation is expected and exact.

Missing, corrupt, unbound or mismatched saved background files stop reading;
restore from an intact backup rather than regenerating or rewriting accepted
assets. If state publication was interrupted, a complete saved orphan remains
non-authoritative. Explicit restore with draft replacement preserves current drafts
in recovery storage and selects that revision's background; acceptance is unchanged.
Export collisions preserve the existing delivery. Do not delete original projects,
accepted dependencies, failed stages or recovery material automatically.

## Background pattern recovery

- **The outline differs from the rendered pattern.** The outline shows the
  editable shape. Use **Preview pattern** to see the irregular waves and ovals
  or the soft tonal regions inside an Abstract contour.
- **An earlier app version cannot open the revision.** Open it with a version
  that supports Irregularity and Abstract. Use an earlier compatible revision
  or delivery with the older version.
- **Generate, Preview or Apply is unavailable.** Use a complete working Result
  and rebuild or disable stale enabled effects. If the pattern draft is stale, use
  **Reload saved pattern** before re-entering the intended changes. Reload
  replaces this control's draft. A generated proposal is temporary until you
  select **Use this pattern** and then **Apply pattern**.
- **Preview exceeds its render budget.** Select a smaller native crop and retry.
- **Turn the effect off while keeping the layout.** If the working Result is
  unaccepted, first check **Explicitly compare pattern on an unaccepted
  candidate**. Use **Turn pattern OFF**. Pending edits remain available. To
  reopen the saved layout, use **Reload saved pattern**. **Compare pattern OFF**
  is a read-only view of the saved Result.
- **Reopen or recover an earlier layout.** **Restore saved revision** recovers
  the pattern from that revision, including an OFF state or legacy absence.
  Acceptance stays separate. For missing or damaged saved assets, restore an
  intact backup. Keep both the presentation and its native editable companion.

## Rim Light recovery

- **No eligible rim** means the traces and direction had zero effective
  support. Check the arrow, the saved matte and the selected silhouette at
  native size. Trace a short edge facing the light and apply it again.
- **STALE** means current alpha or hard protection differs from the saved
  build-time inputs. Choose **Apply Rim Light** to rebuild in the complete
  working view, or **Turn Rim Light OFF** to keep the frozen operands while
  allowing acceptance and export.
- After an interrupted Apply, reopen the complete working view and read the
  saved Rim status. **Rebind pending Rim Light** requires unchanged source,
  dimensions, saved Rim record, alpha and protection. **Reload saved Rim
  Light** opens the saved settings and strokes.
- Rim-bearing revisions require a schema-5 reader. Native editable v12
  deliveries include frozen `rim_alpha16.png` and `rim_hard_protection.png`.
  Use current `alpha16.png` for composition. Keep a framed native companion
  alongside its primary. [Saved Rim Light contract](file-contract.md#saved-rim-light)

## Stars recovery

- **Count or Amount is zero, but the Result still changes.** These controls
  leave Surface relief available. Count zero also keeps placed points. Check Surface relief or use **Compare Stars OFF** to
  bypass both stages. **Compare Relief OFF** retains particles; **Compare Depth
  OFF** retains base stars, placed points and relief. Comparisons use saved settings, so a new
  unapplied form value does not change them.
- **Few particles are visible, or depth looks weak.** Count selects catalog
  entries before clipping, protection and occlusion. A new pattern hides rear
  particles behind opaque alpha and places separated foreground glows when
  enough unprotected subject pixels are available. Examine native
  crops and delivery scale, and try a different seed if appropriate. Tiny dust
  can disappear in an RGB8 thumbnail. Do not infer missing native detail from
  that thumbnail or remove a hard lock merely to expose an accent.
- **Surface relief cannot be enabled.** At least one Lift or Shade oval must be
  configured with a positive corresponding EV. A cleared oval is unconfigured,
  not an image-wide adjustment. Check centre/radii/rotation/softness bounds and
  the independent EV controls. Relief cannot correct the matte or reveal detail
  absent from the source.
- **Apply Stars is unavailable.** Load the matching complete working view and
  check the validation message or use the draft recovery below. For an unaccepted
  working revision, check **Explicitly compare Stars on an unaccepted candidate**.
  A prepared authoring snapshot can retain older raster roles. Choose a complete
  working revision for Stars edits.
- **A placed star is hidden or its position is rejected.** Select the point to
  check its role and status. Background is occluded by the subject. In front
  requires native alpha and an unlocked centre. Open the current saved placement
  to select its exterior padding. Re-enter pending padding positions if the
  placement changed before Apply.
- **Turn Stars OFF or a comparison is unavailable.** **Turn Stars OFF** requires
  a matching complete working view with saved Stars ON. The candidate checkbox
  gates Apply only. The three OFF comparisons use the currently viewed renderable
  revision with saved Stars ON and require any edge preview to be closed.
  Qualifying historical revisions support those comparisons too.
- **Stale Unapplied changes.** Use **Rebind pending Stars** on the matching working
  view when source, dimensions, alpha and hard protection still match and the
  saved Stars record agrees with the form's prior binding. If concurrent edits
  to the project drafts prevented automatic rebind, explicit rebind also accepts
  the record from the form's own verified publication. Source, dimensions, alpha
  and protection must still match. After incompatible changes, use **Reload saved
  Stars** and re-enter the intended edits. **Turn Stars OFF** preserves a different
  pending form. Late receipts retain newer edits.
- **Stars publication was interrupted or durability is unconfirmed.** Keep your
  pending form and reload project status. Inspect the visible revision named in
  the error, or explicitly restore it before retrying. Follow the existing
  [restore recovery procedure](#repair-and-restore-recovery).
- **Work or memory admission failed.** Stars has explicit bounds for additional
  memory, projected scratch and combined work. Native and transformed rendering,
  historical verification and multi-row review products are admitted before
  their additional allocations/publication. A fresh framed editable export
  can exceed the combined work limit even when each render fits individually.
  An intact, validated native companion needs no new rendering on retry.
  Deliberately reduce the count, authored region, layout or review scope where
  appropriate. The application does not silently lower quality, and a disk-space
  success is not a memory guarantee. Preserve existing valid revisions and deliveries while retrying.
- **A valid export blocks processing-cache inspection or clearing.** For an
  active analytic foreground, v11 validation must reconstruct the authoritative
  selected pixels. Its additional-memory allowance can reject a large selection
  even when the original export fit, because export already had those arrays.
  Keep the cache and delivery intact. A different numerical runtime can also
  block exact validation; use the recorded matching runtime. Do not rewrite
  bindings or remove operands to bypass either check.
- **A request is rejected as too large or malformed.** Stars limits the complete
  raw request to 65,536 bytes, rejects duplicate/nonfinite values and requires
  both explicit nullable oval keys in JSON. The TOML omission rule applies only
  to recipes. HTTP's separate 2 MB ceiling remains; unrelated generic CLI
  requests retain their previous policy.
- **An older application cannot open the revision.** Stars requires revision
  schema 4 support, or schema 5 with Rim Light. A subject-aware revision also
  requires the v2 renderer, including when Stars is OFF. Use the updated reader
  with the original project and editable operands.
- **Saved Stars or editable delivery validation fails.** Keep the project and
  affected output for diagnosis. Settings, alpha, hard protection, selected
  foreground and the compositing chain have independent saved bindings.
  Recover the exact intact files from backup, including the original bound alpha
  PNG bytes. For a valid framed primary with a missing or damaged child, restore
  its exact native companion from backup. An identical export retry can reuse an
  intact pair. It refuses to replace an invalid canonical destination or recreate
  a missing child while its primary remains. Alternatively, export from a known
  usable revision to a fresh deterministic destination and keep the affected output.
  A change to presentation geometry alone still uses the same native companion.
  [Framed export recovery](#framed-export-recovery) ·
  [Requested delivery identity](file-contract.md#requested-result-deliveries)

[Stars controls](workflow.md#stars) · [Saved contracts and replay](file-contract.md#saved-stars)

## Cloud recovery

- **The Cloud is hard to see against black.** Use a nonblack swatch such as
  **Charcoal**, confirm **Cloud ON** and a positive **Cloud amount (%)**, then
  apply. Compare the saved Result with **Compare Cloud OFF** at the same zoom.
- **Apply Cloud or Turn Cloud OFF is unavailable.** Load the matching complete
  working revision. For Apply on an unaccepted base, select **Explicitly compare
  Cloud on an unaccepted candidate**. Check the field feedback for invalid colour
  or geometry.
- **Stale Unapplied changes.** On the working view, use **Rebind pending Cloud**
  when the source, dimensions, saved Cloud record and hard protection still
  match the draft's former base. Otherwise, **Reload saved Cloud** replaces the
  pending form with the current saved settings and area. **Turn Cloud OFF**
  uses the saved working record and keeps any pending edits.
- **Publication interrupted or durability unconfirmed.** Reload project status
  and inspect the complete visible revision named in the message. Use **Restore
  saved revision** to continue from it. A successful native Apply can
  still have a pending gallery derivative, which has its own retry controls.
  The accepted revision remains separate.
- **A revision or editable delivery cannot be opened.** Open Cloud revisions
  with a version that supports revision schema 3, including when Cloud is OFF
  (schema 4 when Stars is also present).
  Recover missing or damaged saved operands from an intact backup. For an
  editable framed pair, restore the matching native companion before retrying
  the export. [Cloud file bindings](file-contract.md#saved-cloud)

## Surface texture and Film grain recovery

- Soft light and Film grain preserve exact black. To see material on a pure black
  backdrop, explicitly choose Screen. Inspect grain at 100% if it seems absent in
  a reduced view. Check the affected-area overlay for tonal, target or Clear exclusions.
- Import one opaque grayscale PNG8 or PNG16 within the
  [material limits](workflow.md#surface-texture-and-film-grain). Choose it again if
  a tab or server restart replaced its unsaved material token. A saved material
  stays available through the project even after the external PNG moves.
- If another operation advanced the working revision, rebind only if the saved
  record, material, Clear and protection still match the draft base. Otherwise
  reload the conflicting saved component after inspecting the draft values.
- A missing or damaged saved material, settings, range map or RGB protection
  dependency blocks reuse even with the effect OFF. Restore the exact saved
  asset from a verified backup before replaying or exporting. The original
  material file can have different bytes from the stored canonical copy.

## Mist recovery

- **The Vapor bank covers the wrong part of the frame.** Reposition **Clear
  focus**, then use **Bank direction** under **Pattern and tint**. Use a
  feathered Clear mist area for a second point of detail. Compare the saved
  Result with **Compare Mist OFF** at the same zoom.
- **An earlier version cannot open a Vapor revision.** Open it with a version
  that supports the saved Vapor pattern. Keep a copy of an earlier compatible
  revision or delivery for use with the earlier version.
- **Apply or Turn Mist OFF is unavailable.** Load the current complete working
  revision and wait for the matching native view. For Apply on an unaccepted
  base, select **Explicitly compare Mist on an unaccepted candidate**.
- **Stale Unapplied changes.** Inspect the working edit base and viewed revision.
  **Rebind pending Mist** is available when the source, dimensions, saved Mist and
  hard protection still match the former base. An absent record differs from a
  saved OFF record. Otherwise use **Reload saved Mist** and re-enter your intended
  edits. Reload replaces this form. Turn Mist OFF uses the saved working settings
  and retains pending edits, including already-stale ones.
- **Publication interrupted or durability unconfirmed.** Keep the pending form
  and reload project status. The error includes the original diagnosis and names
  the complete visible revision to inspect or explicitly restore. A pending
  gallery derivative after a successful native Apply has separate status and can
  be retried through the gallery controls. Acceptance remains attached to the
  prior accepted revision.
- **Mist files invalid or a delivery is incomplete.** Preserve the revision and
  delivery folders. Recover intact bound operands from backup. For an editable
  framed pair, restore the matching native companion before retrying an identical
  export. [Mist file bindings](file-contract.md#saved-mist)

## Series framing recovery

- **Malformed or oversized portable file:** retain the original file. Use UTF-8 JSON
  matching the [exact portable contract](file-contract.md#fixed-size-series-settings-and-deliveries),
  including strict integers, unique fields and at most 16384 bytes. Load changes no
  form values until validation succeeds. CLI preset paths must be regular files
  without symlink aliases; the viewer accepts file contents, never server paths.
- **Foreign, malformed or symlinked `series-framing.json`:** preserve it for explicit
  recovery. It belongs to one source identity/dimensions; do not transplant that
  project envelope to another photograph. Reuse a portable preset instead. The
  invalid file disables affected save/reload behavior while explicit valid series
  preview/export and native operations remain independent.
- **Empty mask, stray alpha or source-edge warning:** an empty mask cannot be framed.
  Every positive alpha value participates, so faint outliers can change the fit.
  Inspect Show subject bounds and repair the native mask explicitly. A subject
  touching the source edge may already be clipped; framing restores no anatomy.
- **Wider side margins than requested:** height limits the uniform fit. Change the
  output aspect ratio or margin settings if appropriate; the application will not
  stretch or crop the subject. Enlargement adds no captured detail; very small
  features can disappear on reduction. Inspect final TIFF pixels, not only preview.
- **Changed appearance under partial edges:** Match series regenerates the saved
  background recipe at the output size. Review that choice beneath transparency;
  Add margins has different exact-copy/edge-extension semantics. Unsupported or
  damaged saved backdrop records require an intact backup, not silent regeneration
  of native accepted assets.
- **Stale selection, manifest, source, effect or acceptance:** reload current state,
  select the intended complete saved revision and preview again. Accepted export
  requires that exact selection still be accepted. Draft remains DRAFT. Rebuild or
  explicitly disable each stale enabled effect; no BASE fallback is exported.
- **Busy preview or writer:** wait for the current operation. Preview modes share a
  nonblocking render guard and writers share the project lock. Do not remove lock
  files or start a second queue. A stale delayed response cannot replace newer fields.
- **Stale save or durability uncertainty:** retain unsaved values, choose Reload saved
  series settings to inspect actual visible settings/digest, reapply desired changes
  and save explicitly. Another tab's raw-byte change invalidates CAS even if settings
  look equal. No rollback or automatic overwrite is promised.
- **Low resources, coefficient/phase error or failed allocation:** keep the project
  and existing deliveries. Inspect the reported estimate/free space and choose an
  appropriate smaller requested delivery if desired. The 10 GiB reserve remains;
  a disk check does not guarantee RAM. No automatic cleanup, downsizing or precision
  reduction occurs. Report a sampling-phase error with the requested geometry.
- **Collision, unconfirmed publication or partial duplicate cleanup:** retain the
  destination and stages. An identical retry validates complete bytes and confirms
  publication sync. A successful-publication/cleanup error can leave a partially
  removed duplicate stage; it does not imply the delivered result failed. Earlier
  failed stages and accepted work are not swept. See
  [shared framed export recovery](#framed-export-recovery).
