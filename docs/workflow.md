# Offline manual review

For managed original ownership, first follow the [configured library and safe
import](library.md) instructions, then open the returned base or project path.
The bound checkout selects its Library automatically. In an installation use the
same explicit `--config FILE`. In the window, **Library bases and projects** lets
you select an existing member, create an independent project from a base, and
save a centered mask for reuse. Keep the selected member open throughout an edit.
Use `--experiment` before the command for intentional standalone collection work.

For collection photos, follow the [managed mask workflow](library.md#delivering-a-managed-mask)
to save the chosen base and show the original and masked result together.

For an imported photo, the recovery panel reports the latest Result gallery's
Draft/Accepted or pending status. Repair latest Result preview explicitly repairs pending
output from saved layers; polling and restore do not publish it. Keep the matching
library config when opening the viewer. See the [gallery contract](file-contract.md#current-result-gallery)
and [recovery guidance](troubleshooting.md#native-matte-and-export-recovery).

After [explicit environment/model setup](../README.md) and [model cache setup](guidance.md),
open one source/project. From the repository root, use the environment executable
shown below; shell activation is unnecessary. Use your own paths and select guides
from the actual source.

```sh
.venv/bin/blackmask import /path/to/photo-library/Inbox/source.tif --subject "Yellow flower"
# Reopen the member path returned by the import.
.venv/bin/blackmask open --project "/path/to/photo-library/Photos/FROZEN_FOLDER/projects/original_edits"
```

The command opens the packaged page and keeps one local server running until
Ctrl-C. Manual mask correction requires no account, assistant, network connection,
external editor, support mask or script. Downloading models is a separate, explicit
setup action. Preserve the original capture independently, keep the launch URL
private and do not forward the local port. Use
`open --headless --project /path/to/project` for JSON-only operation; other
documented CLI commands can run in another terminal.

## Source appearance

For a supported SDR-base gain-map JPEG, add `--jpeg-sdr-primary` when creating
the project with `open`, or importing with `import`. This selects the ordinary
SDR image and omits HDR brightness while preserving the complete original.
See the [supported inputs and saved decision](file-contract.md#explicit-sdr-primary-jpeg-import).

Source-development approval is not required. Open a project and start authoring
mask guides. Choose **View → Source** to inspect its RGB8 viewing approximation;
a new project has no Result yet. The saved RGB16 master remains authoritative.

Mask work preserves that master's lighting and colours. Assistance must not
change exposure, white balance, contrast, saturation, colour, sharpening or enable
cleanup, shading or other appearance effects unless you explicitly request them.
Use only the adjustments you request; retain unrelated saved settings and pending
controls. Trimap confirmation is optional; final photographic acceptance remains
a separate explicit action after reviewing the actual masked result.

To retain the look you developed elsewhere, import a supported developed image,
preferably uncompressed RGB16 sRGB TIFF. RAW cannot be used without decoding to
RGB; its conversion settings remain recorded in `source.json`. The tool does not
silently substitute a different white balance when as-shot metadata is unusable:
supported RGB DNGs use their recorded white point and calibration profiles as
described in the [saved contract](file-contract.md#raw-as-shot-white-balance). Otherwise, explicitly
choose a supported rendering or supply a developed TIFF. A different development
requires a separate project, preserving the previous one. The legacy CLI development
review remains optional and does not gate masking; schema-2 projects open without migration; schema-1 projects are refused without writes.

## Author guides and select subjects

Add a stable named SAM group for each subject. Choose whether to retain it and
whether its interior is opaque or uncertain/translucent. Use SAM keep/remove
points or a keep box for that group. Select a role before drawing:

- **Confirmed foreground core** asserts fully opaque source-supported pixels.
- **Confirmed background core** asserts source-visible empty background.
- **Unknown corridor** keeps fine, translucent, defocused or ambiguous detail uncertain.
- **Repair support16** defines allowed changes, with optional inward feather in native pixels.
- **Saved alpha/RGB region lock** copies the selected saved revision’s exact values,
  including partial alpha and corresponding RGB, on repair and full reruns.

Points, rectangles and coarse strokes use the same native rasterizer as the CLI.
SAM hints use points or a keep box; the other roles use points, rectangles or
strokes. Drag on the canvas, or use **Native coordinates** and **Add numeric guide**
with `x,y`, `x0,y0,x1,y1`, or `x,y;x,y;…` for a stroke. A box is half-open: its right
and bottom edges are excluded. Stroke radius and support feather are native pixels,
independent of zoom. Letterbox areas cannot create guides. Choose **Pan only** or
Shift-drag to pan; with canvas focused, arrows pan and +/- zoom. **Fit** resets pan
and zoom; **Native 1:1** gives one displayed pixel per native pixel. A native crop
changes only review, never the master or authoring coordinate system.

Use **Recorded guides** to select and explicitly remove a guide. For locks, remove,
save and prepare before making a new binding; the tool rejects silent lock changes.
Save groups and pending guides before preparation. Saved pending guides survive
reopening. Invalid/conflicting geometry gives an error and preserves accepted work.
**Reload saved inputs** explicitly discards only unsaved browser authoring after
confirmation. Another writer or browser changing the identity makes this authoring
stale; reload before saving rather than overwriting newer work. Export keeps unsaved
browser authoring. Active processing disables guide creation, including canvas
gestures; wait for the operation to finish. Native crop/image loading also blocks
canvas authoring until the displayed pixels and transform agree. Reloading inputs
clears trimap/photo review confirmations and selects the current revision; review
that identity explicitly before approval. Resume requires saved authoring.

## Prepare, review and matte

Choose the permitted write scope as a native half-open rectangle, then **Prepare
saved guidance**. This publishes categorical trimap, quantized support16 and saved
lock assets. It preserves previous alpha and cannot be accepted as a final photo.
Prompted groups generate three native membership candidates. Inspect them with
**Candidate preview**, choose a candidate in its group, save and prepare again.
Candidate score is a model output, not a photographic quality probability.

Optional group morphology needs a retained selected candidate and explicit native
erosion/dilation margins. Inspect **Unreviewed trimap proposal** and **Proposal
unknown boundary**; these suggestions do not replace confirmed categorical cores.
Author actual core/unknown guides against source before the next preparation.

Use **View → Source** to inspect the authoritative **Prepared trimap**, support
and lock overlays; prepared-only revisions have no Result view. Resolve
contradictions and leave fragile areas unknown. Choose **Run full matte** to review
the actual masked photograph. The trimap review checkbox and **Approve prepared
trimap (optional)** let you record a review if useful; neither is needed to run.
A changed draft needs preparation again; saved pending guides cannot be consumed
as if they were already rasterized. All writers share the same nonblocking project
lock; busy/error/review-needed status is visible while comparisons remain readable.

## Make a bounded correction

Inspect matching source/result crops. Mark a NEW confirmed-background core only
where the source supports it. Draw surrounding support with the changed core fully
inside its full-strength interior; feathering must not weaken that core. Add a lock
bound to a saved revision over accepted partial-alpha detail or anatomy to preserve.
Choose a narrow write scope and a larger context rectangle surrounding it. Save
and prepare. Trimap confirmation is optional; review the repaired photograph afterward.

Write a source-supported reason, choose replace/increase-only/decrease-only, then
**Run scoped repair**. Repair consumes the generated immutable support and prepared
guides once. It does not reapply the edit batch. Outside-support and locked alpha/RGB
must remain exact; contradictory cores or incompatible directional policies fail.
Missing/corrupt model, stale input, low disk or an interrupted operation preserves
accepted state and diagnostic artifacts. Fix the displayed cause before retrying.

### Refine a fur or hair edge

1. Open the working matte and choose **Draw edge area on Source**. At **Native
   1:1**, brush a small band over the visible tips and gaps that need work. The
   brush radius starts at 4 native pixels and accepts 1–64. Use a wider brush
   where the source has a broad defocused transition. For keyboard authoring,
   enter a native half-open rectangle within the displayed crop and choose **Add
   edge rectangle**. Keep protected detail outside the marks or use a saved
   alpha/RGB lock. **Undo last mark** removes the last stroke or rectangle. A
   preview can include up to 16 marks.
2. Choose **Preview edge** with **Standard** selected. The installed ViTMatte
   model uses the current trimap and the saved source development at native
   resolution, with RGB8 model input.
   The read context extends up to 64 pixels beyond the write bounds and must fit
   one 1024 × 1024 tile. The preview combines the marks, clips them to the crop,
   and excludes saved locks. A three-native-pixel inward feather blends the
   perimeter into the saved matte. Very narrow marks may blend at reduced
   strength throughout. Changed confirmed cores within the writable area receive
   full strength, and any changed core outside it prevents the preview.
3. Select **Stronger** under **Preview mode** to use native RGB16 detail. To
   compare both modes on the same marks, choose **Edit edge selection** from
   the first preview and preview again in the other mode. Stronger uses source
   detail to separate in-focus strands from nearby gaps. Where the colour or
   fine detail provides weak evidence, it keeps the Standard candidate.
   - In **Mark**, choose **Background gap** for a confirmed empty space. Draw
     inside the repair area. The gap guides the local colour estimate and sets
     the candidate to zero at the mark. The write feather still applies.
   - Choose **Protect tip** to keep the working matte's exact alpha at a tip,
     including partial opacity. The repair feathers inward from the protected
     boundary. Keep gap and tip marks separate and clear of saved locks.
   - Use radius 0 to click a single native pixel for either guide. You can also
     enter a rectangle for the selected **Mark**, including a 1 × 1 rectangle
     from the keyboard. Use up to 16 local guides per preview. These guides
     belong to the repair revision. To change the project's matting guides,
     use the separate guide controls and prepare again.
4. The preview opens on black at **Native 1:1**. Switch **Edge comparison** between
   **Before** and **Preview**, then use **View** to check Source, Alpha, Black,
   Gray and White in the same crop. Enable **Show write area (blue) and protection
   (pink)** to inspect exact coverage, then hide the overlay to judge the edge.
   These are BASE RGB8/alpha8 views. For very faint strands, check the saved RGB16
   master. Look for continuous tapered tips, empty gaps, and smooth falloff where
   the source is defocused. For colour spill at fixed alpha, use the separate
   [Color cleanup comparison](#compare-accept-and-export).
5. **Apply reviewed edge** saves the exact reviewed alpha, mode and marks as an
   editable repair revision. Apply and cancel return **Preview mode** to **Standard**.
   **Cancel edge refinement** discards the unapplied selection and preview. Apply
   or cancel before accepting, exporting a draft or saving a comparison. To
   undo a saved repair, use **Restore working inputs** on the prior complete
   revision. If Apply makes enabled effects stale, explicitly rebuild within the
   required support or disable the affected effects before appearance acceptance
   or draft export. The prior accepted result stays available.

## Compare, accept and export

After a successful matte or repair, choose **View → Result · saved background**
before comparing the result; the page keeps the previously selected view.
Use **Source / result**, the revision selector, Result and black/gray/white diagnostics and
alpha view on identical native crops. For an unobstructed view of the saved appearance:

- Set **Candidate preview → None**, **Canvas authoring mode → Matting guides** and
  **Overlay → None**. Exposure, sharpening, fade, reduction and light marks remain
  visible in their authoring modes even with Overlay set to None. Switching modes
  hides those marks without clearing saved or draft areas; switch back when drawing.
- Set **Saved strength map → None** and **Saved reduction view → Normal**. These
  separate controls can overlay or replace the image even with Overlay set to None.
- Clear any **Compare … OFF** and **Compare BASE** checkboxes, and set **Same native
  crop shading comparison → Saved opacity**. Use the comparison controls again
  deliberately when judging an individual effect. If an appearance layout placement
  preview is visible, choose **Cancel placement preview** to remove its outlines.

Inspect fragile detail, gaps, transparency and seams at native scale. Cached tile
counts describe verified computation reuse, never visual quality. Previews are
RGB8/alpha8 approximations; authoritative saved assets retain RGB16/alpha16 precision.
To save the selected native crop, use **Save a focused comparison → Save comparison**.
The default saves only a labelled JPEG and exact manifest. Selecting **Also retain
this native crop as inspection evidence** saves separate PNG crops for correction work. Choose
an optional presentation mode to include the current margin or series form for
the same selected saved revision. These controls retain unsaved forms and do not
accept the photograph or update the Result gallery. Status reports the actual
saved paths or a recoverable failure. **Open saved comparison sheet** opens the
actual JPEG; **Download exact manifest** saves its bound JSON. These links use
only the completed action’s bounded files; see the [comparison contract](file-contract.md#focused-comparisons).

Only after your photographic review, check its separate box and **Accept current
photograph**. Preparation and computational success never imply this acceptance.

**Export accepted result** uses the accepted pointer even when another working
candidate exists. **Export labelled current draft** is explicitly a draft. Both use
the shared renderer. The default delivery contains Result RGB16 TIFF and PNG8 at
full native pixel dimensions, plus the frozen recipe, manifest and notes. PNG8 has
reduced colour precision. Unchecked independent controls opt into black TIFF/PNG,
transparent RGBA8 (8-bit alpha), or complete editable layers at original size.
Editable does not include the other alternatives automatically. Keep original
captures and the editable project independently. Export directories and
revision/status are displayed on success; an intact retry says **Existing delivery**.
The CLI selects the same choices with repeatable `--variant black`,
`--variant transparent`, `--variant editable`. See the
[delivery contract](file-contract.md#requested-result-deliveries).
Optional color cleanup is now available in the same review window. It starts OFF.
Use the cleanup strength, declared native write scope and project-relative grayscale16
support file. The default support is the current saved guide support. To change it,
author support guides, prepare, then run a complete matte/repair. Trimap confirmation is optional.
Enable on an accepted base, or explicitly check candidate comparison. Compare with
cleanup OFF using the same alpha before human appearance acceptance. Strength .35 is
a starting point, never a recommendation for every photo. Optional protected shading
is described below.

Cleanup estimates nearby background only from confirmed empty source pixels. It
approximates decontamination; it cannot recover true missing colors/detail. Repeated
rendering selects saved corrected RGB16 and never compounds correction. Explicit
Disable recovers master-based RGB with applicable saved-value locks.

Alpha changes make enabled cleanup stale. The viewer then shows BASE-to-BASE
comparisons with cleanup OFF on both sides; appearance acceptance and draft export
are blocked. Earlier accepted complete results and exports remain available separately.
Rebuild using separately declared support covering the changed alpha, preserving prior
corrected RGB outside it and exact saved RGB locks inside. Any changed alpha left
outside the rebuild keeps cleanup stale. Broader work needs explicit broader scope.

CLI uses `.venv/bin/blackmask run PROJECT --request FILE` with schema_version=2, kind="effects",
developed_id, base_revision and inputs_digest copied from current review/state, explicit
scope_xyxy, project-relative support_file and candidate_comparison boolean. Optional
color_cleanup={"enabled":true,"strength":0.35} records an explicit override; omitting
it consumes the current recipe section. Editing the recipe alone does not change saved
appearance. The viewer records actual settings in the effects request without rewriting
editable recipe defaults. Both routes save the same revision/effect contracts.

### Repeat an unchanged adjustment

Apply remains explicit. If the current effects request is fully equivalent after
validation, the viewer reports **Reused current result; no new revision**. Acceptance
and pending unrelated settings/areas stay as they were. Changed safety metadata or
unproven equivalence computes normally. A reused result can still have pending
gallery recovery or drafts that block acceptance. See the
[saved reuse contract](file-contract.md#unchanged-effects-results).
Saved-layer integrity checks still run before reuse, including Fade into background's
cold geometry checks. Repeated spatial Disable uses saved shapes and keeps pending edits.

## Restore, resume and continue without an assistant

Select a saved revision and **Restore working inputs**. Acceptance stays unchanged;
explicitly accept the restored complete result if you prefer it. Unsaved file drafts
normally block restore. The explicit replace checkbox preserves their exact previous
bytes under project `recovery/` before replacement, including malformed drafts.
Saved pending authoring records remain under `requests/`; restore also preserves
the pending pointer in recovery and retires it, even when selecting the same revision. If restore makes an
unconsumed pending batch stale, **Load retained pending guides for review** loads it
against current saved guides. Recheck every source region/group/lock and save before
preparing; loading never runs inference or changes acceptance. Consumed batches are
never reapplied merely because an earlier identity was restored.

Select an interrupted operation and **Resume verified work**. Only valid saved
operands/tiles are reused. Stale recovery records require restarting from current
reviewed inputs; original stages remain retained. Closing the foreground server
interrupts active work; reopen the project and use the displayed recovery status.
Existing accepted exports remain usable. See [recovery details](troubleshooting.md).

## Numbered offline use check

This short check is for an existing project with a complete saved matte and local
model caches after setup. Use a source-supported correction that actually needs
work; do not invent a defect or approve a result just to finish the check. If no
correction is warranted, record that limitation rather than changing good detail.

1. From the repository root, run `.venv/bin/blackmask open --project /path/to/project --sam-cache /path/to/sam-cache --model-cache /path/to/vitmatte-cache`.
   Keep this terminal/server running. Open the printed launch URL in your usual
   external browser before closing the assistant; keep the URL private and local.
   Disconnect the network after the page loads. No further download should be needed.
2. Inspect **Source / result** on matching native crops. Use **Native 1:1**; with
   the canvas focused, arrows pan and +/- zoom, or Shift-drag pans. Source-development
   review is optional; preserve its lighting and colours unless a change is requested. Review
   black, gray, white and alpha views; previews have reduced precision.
3. Choose **Confirmed background core** and draw a NEW small core only over
   source-visible empty background needing correction. Exclude uncertain wings,
   webs, fine detail and protected subject pixels; leave ambiguity unknown.
4. Choose **Repair support16** and draw surrounding support. If using **Inward
   feather px**, keep the entire changed core inside the full-strength interior,
   away from the feathered boundary. Do not include unrelated detail merely to
   enlarge the correction. Choose **Saved alpha/RGB region lock**, select **Lock
   saved revision**, and draw over saved partial-alpha detail that must stay exact.
   Keep known cores away from incompatible locked/unknown detail. Numeric geometry
   through **Native coordinates** and **Add numeric guide** is also available.
5. Set a narrow **Write scope x0,y0,x1,y1** containing the intended support and a
   larger **Repair context x0,y0,x1,y1** containing nearby source context. Choose
   **Save groups and pending guides**, then **Prepare saved guidance**. Inspect
   **Prepared trimap**, support and lock overlays against source. Correct conflicts
   explicitly. Trimap confirmation is optional; you can continue directly to repair
   and review the masked result.
6. Enter the actual defect in **Source-supported repair reason**, choose **Replace
   within support** under **Merge**, and choose **Run scoped repair**. Wait for
   completion. On any error, preserve saved work and address the displayed cause;
   success in computation alone does not mean the photograph improved.
7. If cleanup, shading, Local sharpening, Local exposure, Local tone curve, Local texture,
   Rim Light, Shadow fade or Fade into background was enabled, changed alpha can make it
   **STALE** and switch comparisons to labelled BASE views. Before accepting or
   exporting the current appearance, rebuild each stale effect from its reviewed
   support/protection or explicitly disable it: **Explicitly disable cleanup**,
   **Explicitly disable shading**, **Reset Local sharpening**, **Reset exposure**,
   **Disable tone curve**, **Disable texture**, **Turn Rim Light OFF**, **Reset Shadow fade**,
   or **Disable fade**. Follow the existing
   [cleanup recovery](#compare-accept-and-export),
   [shading recovery](#protected-inward-shading),
   [sharpening recovery](#local-sharpening), [exposure recovery](#local-exposure),
   [tone curve recovery](#local-tone-curve), [texture recovery](#local-texture),
   [Rim Light recovery](#rim-light), [Shadow fade recovery](#shadow-fade)
   and [spatial fade recovery](#fade-into-background)
   instructions; an amount/opacity change alone
   does not rebuild an alpha dependency. Earlier accepted results/exports stay saved.
8. Compare source, prior saved result and current result on the same native crop,
   with overlays off, on black/gray/white and alpha. Check the corrected background,
   support boundary, locked partial detail, transparency and seams. Only if the
   result is acceptable, check the separate photographic-review box, choose
   **Accept current photograph**, then **Export accepted result**. Otherwise retain
   the earlier accepted result and revise or restore; do not accept automatically.
9. Note the accepted export directory. Select an earlier **Restore saved revision**
   and choose **Restore working inputs (acceptance unchanged)**. Use explicit draft
   replacement only after reviewing its preservation warning. Confirm acceptance
   and the existing export stay intact. Stop the server with Ctrl-C only after work
   finishes; rerun the same open command to reopen saved state. The accepted export
   remains usable independently. Do not reaccept a restored revision unless you
   actually prefer and have reviewed it.

Record what you observed and any step you could not perform. These instructions
do not show that human photographic review, usability testing, or offline use has
occurred. A partial-alpha lock check requires real saved partial detail.

An optional interrupted-recovery check is separate from normal use. If an operation
was interrupted, reopen, inspect **Interrupted operation**, and use **Resume verified
work** only when its saved inputs remain valid. Do not deliberately interrupt a
normal correction just to complete this walkthrough; retain accepted output and
recovery artifacts when testing interruption separately.

Contributors additionally need Node.js to execute the shipped JavaScript coordinate
regression; Node is not required to install or operate the application.

## Optional assistant

[Bounded assisted review](assistant-workflow.md) records an explicit cycle, source-visible defect, at most two repair attempts total, matching comparisons and review-needed disposition through the same commands. Manual controls above remain independent of this optional history. Human approvals remain separate.


## Protected inward shading

Shading starts OFF and does not repair a mask. In the same review window, choose
your photograph's native width, direction (0 right, 90 down), opacity, declared
support and explicit protection. The default uses the current saved guide
protection mask (categorical8); it may be empty. Author saved alpha/RGB lock
guides for the selected details in the existing guide controls, then prepare,
complete matte/repair. Trimap confirmation is optional. No external mask script is needed.
Explicit categorical16 files are also supported. Select hairs, antennae, web,
tips, genuine highlights and bee yourself; automatic attenuation cannot guarantee
their protection. Use the enable/rebuild button only on an accepted mask or with
the explicit candidate-comparison checkbox. W16 stays separate from opacity.

Compare the same native crop at 0%, 12% and 24% with the preview selector. Labels
show the displayed revision, effective opacity, encoded sRGB, width, cleanup
and baked RGB8 preview precision. BASE and stale views label all optional effects OFF. These are
comparison strengths, not defaults or photographic approval. The BASE checkbox
turns all optional effects off. The global opacity button reuses saved W
without a model or mask rebuild; it does not change geometry/protection. Explicit
disable preserves saved layers. Rebuilding one effect never rebuilds the other.

After alpha repair, each enabled dependent effect becomes stale if its saved
alpha differs. Both sides of comparisons then show labelled BASE views. Rebuild
each stale effect only within its declared support, covering all changed-alpha
dependencies, or explicitly disable it before accepting/exporting appearance.
Accepted complete revisions and exports remain saved separately. For a new
protection choice rebuild within explicit support; prior protected W=0 samples
remain protected. Human comparison decides whether shading improves the photo.

To try the smoother transition across soft edges on a previously shaded photo,
choose **Enable / rebuild shading within declared support**. Compare the new
draft with the saved revision on the same native crop. Background edits and the
global opacity button reuse the old revision's saved shading weight.

CLI uses the existing `.venv/bin/blackmask run PROJECT --request FILE`. Add, for example,
`shading={"enabled":true,"opacity":0.12,"width_px":YOUR_WIDTH,"direction_degrees":YOUR_DIRECTION}`
and `shading_protection_file` to the common effects request. Values shown as
YOUR_WIDTH/YOUR_DIRECTION are placeholders, not executable JSON. For opacity
only, keep geometry identical, set `opacity_only=true`, omit protection file,
and supply the new scalar opacity. Omit cleanup to retain its saved state.
See [the file contract](file-contract.md#optional-protected-inward-shading) for
exact assets, stale rules and editable editor handoff.


## Local exposure

Use **Local exposure** to brighten or darken existing photographed detail in one
selected area. It works offline without models or an external mask editor.
It cannot recover detail absent from the saved matte, recover clipped highlights,
or restore captured sharpness. Final photographic acceptance remains your decision.

1. Complete the matte/repair and load the current working revision. Choose
   **Canvas authoring mode → Local exposure area**. This authoring is separate
   from the matting guides and needs no trimap approval or model pass.
2. Select **Apply area** or **Protect area** and draw a brush or rectangle on the
   working revision. If you are viewing an older revision, return to the working
   revision before adding either kind of shape with the pointer or keyboard.
   Brush radius and inward feather are native pixels. Protection has hard edges.
   For keyboard authoring, enter a native half-open rectangle and activate
   **Add exposure rectangle**. Review the draft shape list; remove individual
   shapes or clear the draft when needed. Existing saved guide locks always apply.
3. Set EV from -3 to +3 (0.1 steps). Default OFF / 0 EV is unchanged appearance.
   If the complete candidate is unaccepted, explicitly enable candidate comparison.
   **Apply / replace exposure area** saves this one adjustment and replaces its
   previous area. Saved area/protection/settings remain independently recoverable.
4. **Apply amount to saved area** reuses its saved selection and protections.
   It leaves pending area edits unsaved. Saved and draft status are shown
   separately. Unsaved EV and candidate-comparison edits survive unrelated actions
   such as export. If project inputs change, those settings stay visibly stale;
   reload saved inputs before applying them to the new revision. Successful exposure
   application/reset or an explicit reload clears the settings draft; area edits
   remain separate. Repeated application starts from unexposed RGB, so it never
   stacks exposure on previous exposure.
5. **Compare exposure OFF** previews the same alpha with saved cleanup, Local
   sharpening and shading retained. It recalculates Local tone curve, Local
   texture, Rim Light and Shadow fade from the exposure-OFF input. Source and alpha views
   are unaffected. The BASE checkbox turns all optional effects off. Comparison
   is read-only. [Hide authoring marks](#compare-accept-and-export) before judging
   native black/gray/white views, feather edges, noise and highlights. The clipping
   count is affected pixels with at least one channel above linear white before
   clamping, over eligible selected pixels; it is not a photographic quality score.
6. **Reset exposure** saves OFF / 0 EV while retaining the recoverable saved area.
   Reload reopens saved authored geometry; scalar-input areas remain available
   for amount changes. If alpha changed, rebuild the area or reset exposure
   before acceptance/export. Other stale effects require their own recovery.
7. Export a labelled draft for comparison. Native exports with **Include complete
   editable layers at original size** include both selected
   and unexposed RGB16 plus editable support/protection/alpha/settings. Preserve
   them together; the selected foreground already includes exposure once.

CLI/assistant requests use the same `run PROJECT --request FILE` effects operation.
See [the local exposure file contract](file-contract.md#optional-local-exposure)
for authored/scalar inputs, strict field rules, scope coverage and reconstruction.
The exposure-only comparison is distinct from all-effects-off BASE comparison.


## Local tone curve

Use **Local tone curve** to adjust the brightness of existing detail across a
selected part of the subject. The curve runs after Local exposure and before
Local texture, Rim Light and Shadow fade. It uses the same gain for all three linear RGB channels, with less
lift where a channel is close to clipping. Alpha is preserved.

1. Load the complete working revision. In **Canvas authoring mode**, choose
   **Tone curve area**. Select **Apply area** and draw a **Brush** or
   **Rectangle**. Enter brush radius and inward feather in native pixels.
   For keyboard authoring, enter a half-open `x0,y0,x1,y1` rectangle, then
   choose **Add tone curve rectangle**. Draw hard **Protect area** shapes over
   highlights or fine edges to keep their incoming RGB. Apply shapes use the
   blue overlay and Protect shapes use magenta.
2. Use **Add point** and enter **Input luminance (%)** and **Output luminance
   (%)** in 0.01% steps from 0.01% to 99.99%. The plot shows the draft against a
   diagonal reference. Both axes must strictly increase when ordered by input.
   Use **Remove point** to delete a point. The fixed endpoints are 0% and 100%.
   An empty list is diagonal. A highlight interval on the diagonal preserves
   the incoming RGB in that range.
3. Choose **Apply / replace tone curve area** to save both the points and
   the area. Use **Apply curve to saved area** to change points while keeping
   saved support and protection, including registered masks with no authored
   shapes. Each enabled Apply on an unaccepted working revision needs **Explicitly
   compare tone curve on an unaccepted candidate**. Pending area and point
   edits have separate status. Reload a stale draft with **Reload saved curve**
   or **Reload saved area**, then re-enter any changes you still need.
4. Choose **Compare Local tone curve OFF** and inspect the same native crop on
   a diagnostic backdrop with authoring marks hidden. Alpha stays the same,
   and downstream Local texture, Shadow fade and spatial highlights are recomputed. Compare
   leaves the selected revision unchanged. If alpha changes, the enabled curve
   becomes stale. Replace its area against the new alpha or **Disable tone
   curve**. Disable keeps the saved points and operands for recovery.
5. Reopen the project offline and confirm the saved points and area. Export
   with **Include complete editable layers at original size** to retain the
   RGB16 curve input, masks and settings. Presentations can include a native
   editable companion. Inspect the result before accepting the photograph.

See [Local tone curve settings and replay](file-contract.md#optional-local-tone-curve).

## Local texture

Use **Local texture** to bring out captured tonal variation at a chosen size,
such as feather bands. Try a wider [Local sharpening](#local-sharpening) Detail
size or a restrained [Local tone curve](#local-tone-curve) first when either can
give the desired separation. Texture runs after the curve, before Rim Light and Shadow fade.

1. On the complete working revision, choose **Canvas authoring mode → Local
   texture area**. Draw **Apply area** or hard **Protect area** shapes with
   **Brush** or **Rectangle**. For keyboard authoring enter a native half-open
   rectangle and choose **Add texture rectangle**. Inward feather softens the
   Apply boundary. Protect keeps incoming RGB16 exact, including partial-alpha pixels.
2. Set **Strength** (0–100%, default 0%) and **Detail scale** (2–16 native pixels,
   default 4). The scale is the wider Gaussian sigma and is independent of brush
   radius. At 4 px it favors repeating detail about 13 px apart. **Grain guard**
   (0–2% linear luminance, default 0.05%) suppresses weak changes, which can include
   faint subject detail. **Protect highlights** (0–100%, default 100%) reduces both
   directions of the adjustment in bright areas. Texture starts OFF.
3. Use **Apply / replace texture area** to save settings and shapes, or **Apply
   texture settings to saved area** to keep the saved shapes. Enable the explicit
   candidate comparison checkbox for an unaccepted working revision. Area and
   settings drafts are independent. Reload either saved draft if the target changes.
4. Use **Compare Local texture OFF** on the same native crop with marks hidden.
   Check the subject detail, grain, highlights and silhouette on black, gray and
   white. Check the whole frame for lighting or color drift. Compare creates no
   revision. Reject visible rims, flattened tones or amplified grain.
5. **Disable texture** retains the saved area and settings. A changed matte makes
   enabled Texture stale. Rebuild with **Apply / replace texture area** or disable
   before accepting or exporting that stale candidate. Settings-only Apply requires
   a current alpha dependency even after disabling. A new RGB lock keeps its native
   RGB exact and can change nearby Texture pixels within the saved Apply area.
6. Choose **Include complete editable layers at original size** for replay from the
   post-curve RGB16 input and independent masks. Keep the native companion with a
   presentation export. Inspect the result before accepting the photograph.

See the [Local texture settings and replay contract](file-contract.md#optional-local-texture).

## Rim Light

Use **Rim Light** for a few short accents where the saved silhouette faces the
photographed light. Keep the existing matte and trace the portions you want to
accent. Open holes and gaps in the matte can receive Rim Light. A crease or the
edge between two opaque subject parts shares the matte interior and receives zero.

1. Open the complete working revision. Choose **Trace on Source** and draw short
   strokes over the silhouette. With the keyboard, choose **New stroke** in
   **Draft strokes**, enter native integer `x,y` pairs separated by spaces or line
   breaks, then choose **Add typed stroke**. Select an existing stroke to edit its
   points. **Remove selected stroke** and **Clear draft strokes** edit the draft.
2. Use **Amount (%)** from 0 to 100, initially 35%. **Width (native pixels)** is
   from 1 through the smaller of 64 and the image's short side. Its suggested
   starting value is based on the short side. Set **Light direction** clockwise
   from right. Right is 0°, down is 90°, left is 180°, and up is 270°. The initial
   315° arrow is a manual starting point. Point it toward the photographed light.
3. Turn on **Rim Light ON**, then choose **Apply Rim Light**. Enable **Explicitly
   compare Rim Light on this unaccepted candidate** for an unaccepted working
   revision. The enabled draft needs at least one trace over an eligible lit edge.
   With no eligible samples, Apply reports the problem and preserves saved work.
4. Choose **Compare Rim Light OFF** on Result, Black, Gray or White. Other saved
   adjustments stay active, including downstream Shadow fade. Check the same
   crop and the intended output size. Pay attention to thin antennae, saturated
   tips, the opposite edge and edges between overlapping subjects.
5. **Turn Rim Light OFF** keeps the saved strokes and build-time dependencies.
   Changed alpha or hard protection makes enabled Rim Light stale. Apply the
   traces again to rebuild, or turn it off before accepting or exporting.
   **Rebind pending Rim Light** requires the same source, dimensions, saved Rim
   record, current alpha and hard protection. **Reload saved Rim Light** replaces
   the draft. Saved history is available for comparison.

Native editable exports include the pre-Rim RGB16 and frozen Rim operands.
Keep the native editable companion with Add margins or Match series.
See the [saved Rim Light contract](file-contract.md#saved-rim-light).

## Fade into background

Use **Fade into background** to make a subject disappear toward the chosen
background while keeping its editable mask. The blend can tint or brighten as
well as darken. Choose the background first. Shadow fade remains independent;
this feature does not change its Amount or Preserve highlights. Enabling this
feature switches off Protected inward shading and retains its saved settings.
Enabling inward shading switches this feature off. Disabling either does not
automatically revive the other.

**Fade target** defaults to **Base backdrop**. Choose **Lit backdrop** to let the
subject fade into the base plus saved Background light. At full effective fade,
the subject reaches that target. Background pattern alters only the displayed
backdrop. The fade uses the base when Background light is absent, OFF or zero.
Black, Gray, White and transparent views always use Base backdrop.
**Compare Background light OFF**
removes light from the Result backdrop and the Lit backdrop target. **Compare
Cloud OFF** and **Compare Mist OFF** keep the selected fade and light. These
comparisons use the saved native view.

Target edits join the same draft as the shapes. **Apply fade shapes** saves the
choice. **Disable fade** uses saved settings, and **Cancel / reload saved fade
shapes** restores the saved form. A transferred fade layout or shape default
keeps the target project's choice.

### Oval only

1. Select the working revision and **Canvas authoring mode → Fade shapes**.
   In **Fade into background**, select **Fade ON**, **Use oval**, and clear
   **Use arcs**. Choose **Oval** in **Selected shape**.
2. Position **Centre X/Y**, **Unfaded centre width/height**, and **Rotation**.
   These are native pixels and clockwise degrees. Drag the selected handles or
   enter numbers; Shift-drag pans and the existing zoom controls retain registration.
3. Set **Transition width** and **Fade strength (%)**. Inside the inner oval
   there is no contribution; outward along each ray the fade reaches a plateau
   beyond the transition. Place a disappearing tip beyond the outer boundary.
4. Adjust this feature's **Preserve highlights (%)**. Optional explicit protection
   uses **Optional aligned categorical protection file (project-relative)**: a
   full-size PNG containing only 0/255 (8-bit) or 0/65535 (16-bit). Saved locks and
   previous protection remain protected. A mask boundary alone is not protection.
5. Draft outlines are labelled **Unapplied fade shapes**; images and strength maps
   still show the saved revision. Select **Explicitly compare an unaccepted
   candidate** only when you intend that choice; it starts unchecked. Otherwise
   enabling needs an accepted base. Choose **Apply fade shapes**, then inspect
   the saved photograph and **Compare Fade OFF**. OFF retains Shadow fade and
   the selected background. It creates no revision.

### Arcs only

1. Select **Fade ON**, clear **Use oval**, and select **Use arcs**. Click
   **Add arc**, then the image to place its centre. Keyboard activation of Add
   places it at image centre. New arcs start at zero strength. Up to 32 are retained.
2. Select an arc in **Selected shape**. Set **Centre X/Y**, **Rotation**,
   **Span (endpoint to endpoint)** and **Bend**. Negative bend is supported.
   The middle handle follows the actual curve midpoint. Use **Flip arrow** or
   **Fade direction** to choose which side fades.
3. Set **Transition width**, **End softness** and **Fade strength**. Beyond the
   transition in the arrow direction the contribution stays at its plateau;
   there is no trailing taper. Softness applies laterally near the endpoints.
   Keep a disappearing tip within the core span: tips near a soft endpoint
   receive less fade. Inspect neighbouring branches that enter that soft region.
4. Add another arc for a different petal or branch. Select by the list when
   outlines overlap. **Duplicate arc** creates an independent copy; **Selected
   arc ON** disables just that contribution, **Use arcs** disables the group,
   and **Remove arc** removes only the selected draft arc. Inactive settings
   remain saved. **Cancel / reload saved fade shapes** restores this form without
   discarding unrelated effect drafts. Escape cancels placement or reloads the form.
5. Apply and compare as above. Reopening the project restores saved vectors and
   switches. No drag, numeric edit, map choice or opacity change saves a revision.

### Oval and arcs together

1. Select both **Use oval** and **Use arcs**. Establish a broad oval, then add
   local arcs where more fade is needed. Each keeps its own position and strength.
2. Overlap uses the strongest contribution, once. A weak arc cannot undo a
   stronger oval. Opposing arcs, soft endpoints and arbitrary photographic paths
   can change direction through the combined field; only each shape's specified
   local direction is monotonic. Photo brightness also depends on source colour,
   alpha, protection, highlights and the target background.
3. Use **Saved strength map → Selected shape**, **Combined geometry**, and
   **Effective after protection / highlights**. Selected shows that saved shape's
   strength; disabled shapes/groups show zero. Combined includes shape strengths;
   effective also includes the master switch, protected regions and highlights.
   **Map display opacity** affects only the display. An unapplied new arc has no
   saved map. Check endpoints, junctions, adjacent traces and the full photograph.
4. Apply, inspect **Compare Fade OFF**, and keep the result as a labelled draft
   until a person accepts the photograph. Computational checks do not accept it.

After an alpha change, enabled Fade into background can become **STALE**. Reload
the current form, then Apply to explicitly rebuild from the saved vectors, or
choose **Disable fade**. Disable works on a valid working revision without an
accepted/candidate gate; it retains operands and protection. Invalid or corrupted
saved assets must be recovered from a valid revision rather than silently repaired.
Other stale effects require their own recovery. Earlier accepted work remains saved.

To reduce Fade into background or Shadow fade in selected areas, first save that effect's settings, then use
**Reduce fade locally**, choose its **Target**, and select **Canvas authoring mode → Fade reduction**. Draw a brush
stroke or enter a half-open native rectangle and choose **Add reduction rectangle**.
Set the native brush radius, inward feather and reduction amount. Select a saved
region to edit its amount/feather, update a rectangle or remove it. Overlaps use
the strongest reduction; 100% restores this effect's input locally. Other effects
remain applied. Feathering stays inside the region, so a narrow region with wide
feather may never reach full reduction. Limits are 128 regions and 8192 total
stroke points per target.

Drawing, numeric changes and **Clear target reduction** only change the draft.
Choose **Apply reduction** to save a new revision; use an accepted base or explicitly
select candidate comparison. **Cancel / reload saved reduction** discards this
target's unapplied edits. Saved coverage displays the stored reduction, while
**Reduction OFF** shows the selected effect's original fade strength. **Compare Fade OFF** and
**Compare Shadow fade OFF** turn off their entire effect for comparison. These views do not save changes.
Each target keeps its own draft. Switching targets, clearing or reloading one does not erase the other's edits;
a successful save makes an older draft on the other target stale.

Shadow reduction restores its unfaded input by reducing the darkening exponent. It leaves
Fade into background's settings and reduction unchanged. Its brighter input can change
downstream highlight preservation, so compare the complete saved result as well as each effect.

A draft retains its original revision identity. If saved inputs change, it stays
visible as stale and must be reloaded before Apply; failed saves and late responses
do not consume newer edits. Reduction cannot repair an old alpha dependency, even
when the effect is disabled. Rebuild the effect explicitly first. Settings changes
and effect OFF retain reduction; clearing it saves an empty reduction in a new
revision. Older software may reject revisions with reduction. Preserve earlier
revisions/exports and use updated software, or restore a pre-feature revision with
compatible tooling. No existing revision is rewritten.

Native export with editable selected retains pre-spatial foreground, alpha, combined weight, protection,
settings, reduction geometry/raster when present, and background as separate editable operands. Transparent viewing RGB
retains the tint toward the selected background; alpha is unchanged. Black/gray/
white diagnostics change the backdrop but keep that same fade target.

Select **Include native editable companion** for a framed or Match series export
to receive a presentation folder **and a native editable folder**. This is opt-in,
even for a saved spatial record that is ON, OFF or zero strength.
Keep both siblings and their names for portable reconstruction. The presentation
contains compact flattened results; its manifest binds all companion files. A
native-only partial result or visible-but-durability-unconfirmed error is still an
error: retain the named folders/stages, inspect them and retry the identical export.
Retry verifies existing bytes and never overwrites a different delivery. The pair
publishes sequentially, so one folder can remain after failure. See the normative
[saved and delivery contract](file-contract.md#optional-fade-into-background).

## Shadow fade

Use **Shadow fade** for soft interior subject fading independently of Local exposure.
It works offline with saved layers and never runs a model. Keep any accepted exposure
adjustment; fade has its own area, settings, protection, comparison and reset.

1. Complete the matte/repair and load the working native view. Choose **Canvas
   authoring mode → Shadow fade area**, then Apply/Protect and Brush/Rectangle.
   Softness is inward feather in native pixels on Apply shapes; Protect is hard.
   For a non-drag route, enter half-open native rectangle coordinates and click
   **Add fade rectangle**. Review, remove or clear draft shapes. Saved locks apply too.
2. Set **Amount** and **Preserve highlights** with sliders or numeric percentages.
   Amount 100% gives at most six stops of linear-light darkening. Highlight
   preservation is tonal: explicitly protect dim hairs, saturated petals and
   translucent detail. It cannot recognize detail or restore absent capture data.
3. For an unaccepted complete candidate, explicitly check candidate comparison.
   **Apply / replace fade area** saves the one area and removes the old one.
   **Apply fade amount to saved area** changes settings using saved operands only;
   pending area edits remain unsaved. Unsaved Amount, Preserve highlights and
   candidate-comparison settings survive unrelated actions such as export and
   failed submissions. If project inputs change, those settings stay visibly stale;
   reload saved inputs before applying them to the new revision. Only a matching
   successful application/reset or explicit reload clears the settings draft.
   These controls are frozen during writers; area/protection drafts remain separate.
   Settings apply afresh without compounding.
4. **Compare Shadow fade OFF** retains cleanup, sharpening, exposure, the curve,
   texture and shading. **Compare exposure OFF** recalculates the curve, texture
   and fade from exposure-OFF RGB. BASE disables every optional effect.
   Selecting a comparison clears the others. [Hide authoring marks](#compare-accept-and-export),
   then inspect the same native crop on black/gray/white and alpha. Source and alpha stay unchanged.
5. **Reset Shadow fade** saves OFF / 0% and retains the saved area, other effects
   and pending area edits. Reload discards unsaved area edits and loads saved geometry.
   Scalar-input areas remain usable for amount changes even without authored shapes.
6. If alpha changed, rebuild fade or reset it. Each other stale effect needs its
   own rebuild/disable before accepting or exporting appearance. Prepared revisions
   still need completed matte; trimap confirmation is optional and acceptance is separate.
7. Export a labelled draft. For recovery layers, select **Include complete editable
   layers at original size** in a native export and preserve selected, unfaded, unexposed, base and source
   RGB16 plus alpha, independent settings/support/protection and any shading W16.
   The selected foreground already contains fade and exposure once. Follow the
   [saved-layer replay order](file-contract.md#optional-shadow-fade); never apply
   fade a second time to the selected export. Decide photographic acceptance only
   after native inspection; synthetic checks cannot supply that decision.

## Background appearance

1. Open a project with a complete matte and choose **Result · saved background**
   in **View**. The revision selector must show the current working revision
   before applying. Prepared-only state still needs matting; trimap confirmation is optional.
2. Under **Background appearance**, choose **Background tone** or enter a six-digit
   `#RRGGBB` colour. **Pure black** selects `#000000`; **Warm dark** selects
   `#120708`. Shortcuts keep the variation slider unchanged.
3. Set **Background variation** with the slider or a fractional numeric percentage.
   Zero is uniform; 55% gives up to ±0.55 stops and 100% up to ±1 stop over one
   fixed broad wash. Pure black stays exactly black at every strength. New
   projects explicitly start at warm dark / 55%; older saved projects remain
   black until you apply a change. This default still needs your photographic judgment.
4. Unsaved controls do not render. Click **Apply background** and wait for the
   saved revision and saved settings to update. For an unaccepted candidate,
   explicitly select the background candidate-comparison checkbox first.
   Apply changes only the backdrop. Save/prepare pending matting guides first;
   unrelated unsaved exposure/fade areas and values remain in the page.
5. Inspect **Result**, then **Black diagnostic**, **Gray diagnostic**,
   **White diagnostic**, **Source** and **Alpha8 view**. These diagnostics keep
   their original meanings. Compare Shadow fade OFF independently: it retains
   the same background. Exposure OFF also retains it. Global BASE and stale
   foreground-effect comparisons use pure black with all foreground effects OFF.
6. Use **Export labelled current draft** for a labelled unaccepted delivery, or accept the
   inspected photo and export the accepted result. `result_rgb16.tif` is the
   chosen-background image; `result_RGB8_VIEW.png` is a reduced-precision preview.
   Select the black alternative for `black_rgb16.tif` and its PNG view, which
   always use pure black. Request a native editable export to retain
   `background_rgb16.tif`, `background_settings.json`, selected
   `foreground_rgb16.tif`, `alpha16.png`, saved shading W16/opacity and the other
   editable operands. Straight transparent RGBA8 does not include the backdrop.
7. To return to black, select **Pure black** and **Apply background**. To recover
   another appearance, use **Restore saved revision**; it restores that revision's
   background, including legacy absence, without changing final acceptance.
   **Reload saved inputs** discards unsaved controls and reloads saved values.

The background changes flattened partial-alpha colours, including protected
translucent edges; protection preserves underlying foreground RGB/alpha. It does
not freeze their old black composite. The field is generated at native resolution
and saved; crops slice those same pixels and screen resizing happens afterward.
Generating the saved backdrop uses no model, internet or photographed-detail synthesis.
The live Result, native review Result PNG and opaque RGB8 Result previews and deliveries
spread rounding steps across pixels wholly covered by the varied backdrop. This reduces
visible bands while retaining the chosen tone and variation. New overviews,
comparison JPEGs, gallery previews and portable recipe thumbnails use the same
backdrop dithering. For a pending gallery preview, use **Repair latest Result
preview**. These viewing copies are still 8-bit. Inspect native RGB16 in a suitable
colour-managed viewer when judging very dark tones.
A processed sRGB RGB16 TIFF is not sensor RAW. See the [saved contract](file-contract.md#saved-background-appearance).

## Background light

**Background light** adds one reversible light behind the saved matte. It starts
OFF and is independent of Background appearance's tone and variation. It preserves
the selected foreground RGB, alpha, protection and foreground-effect settings.
Partially transparent edges naturally show the changed backdrop, including
protected translucent pixels; the underlying protected data stays unchanged.

1. Complete the matte and select the current working native view. Use an accepted
   base, or explicitly select candidate comparison for a draft.
2. Under **Background light**, select **Light ON** and **Soft oval**. Begin with
   the neutral white tint and a low brightness; the initial 10% is an example,
   not a photographic recommendation. Brightness is a peak light level on black,
   not exposure EV or opacity. Numeric percentages retain fractions.
3. Choose **Canvas authoring mode → Background light**. Move the centre, resize the
   two outer radii and rotate with handles or their labelled numeric fields.
   **Softness** controls the transition inside the outer ellipse. A smaller
   softness leaves a wider plateau; 1 softens all the way from the centre.
4. Select **Apply Background light**. Until Apply, only the labelled draft outlines
   change; the image continues to show saved pixels. Apply saves this control
   even with Light ON unchecked. It does not consume pending base or subject edits.
5. Hide the light outlines and use **Compare Background light OFF**. Inspect dark
   detail and partially transparent edges. This read-only comparison retains
   the base and foreground effects; Source/Alpha and black/gray/white diagnostics
   keep their existing meanings.
6. For a broad side light, switch to **Broad directional gradient**. Set centre,
   rotation and transition width. The arrow points from light toward dark;
   **Reverse gradient direction** rotates it by 180 degrees. Each shape retains
   its own draft geometry while switching in this session. Apply replaces the
   single saved light; earlier saved shapes remain in revision history.
7. **Turn light OFF** uses the current saved light with only its enabled flag
   changed, preserving the exact saved field. It retains even invalid or stale
   pending light edits. **Reload saved light** explicitly replaces only this
   control's pending edits. Turn OFF is unavailable before a light has been saved.
   For a stale draft, reload and re-enter intended edits before Apply.

Pure-black base shortcuts and portable appearance loads affect the base or their
selected foreground controls; they do not change this light. The light cannot be
transferred in an appearance recipe. If a bright backdrop clips, lower light
brightness to preserve its variation. This feature adds no rim detail or missing
subject detail and does not repair alpha.

Native Result, crops, saved review and gallery use the saved RGB16 light. **Add
margins** copies that native Result and extends its displayed backdrop at the edge.
**Match series** regenerates the base on the output canvas and evaluates the light
with the same subject-relative transform, including outside the native rectangle.
When **Fade target** is **Lit backdrop**, Match series fades toward that displayed
output backdrop. Its reduced preview is approximate. Black and transparent
deliveries use the unlit fade target and omit visible light.

For recovery, request **editable**. Native editable delivery keeps the unlit
`background_rgb16.tif` separately from `background_light_rgb16.tif` and
`background_light_settings.json`, even OFF. Presentation editable delivery has a
bound native companion; keep both folders. See the [saved light contract](file-contract.md#saved-background-light)
for reconstruction. Restore prior revisions through the ordinary workflow;
restoring never grants photographic acceptance.

### Gentle local exposure on the subject

When captured subject detail itself needs brightening, **Local exposure** is a
separate, optional adjustment. Complete the matte, load the working revision,
choose **Local exposure area**, and draw a feathered Apply area over the dark
detail with Protect areas over highlights or details to retain. An optional
+0.1 EV comparison can be a starting point. Try +0.2 or +0.3 only if useful,
within the existing -3 to +3 range.
Use **Apply / replace exposure area** once, then **Apply amount to saved area**.

Compare exposure OFF with authoring marks hidden. Inspect noise, clipping and
fine edges. **Reset exposure** retains the saved area. Exposure changes selected
subject RGB by design, with source and alpha recoverable; it cannot restore
missing or clipped detail or fix a mask. Downstream fade highlight weighting can
change because exposure precedes fading, and exposure OFF recalculates that
weighting. Background light never enables exposure automatically.

## Background pattern

Complete the matte first and select the working **Result**. **Background pattern**
starts OFF at 28% **Strength**. **Neutral gray** uses `#010101` and `#202020`.
**Cool charcoal** uses `#010205` and `#141D27`. **Warm charcoal** uses `#040201`
and `#251913`. Enter two custom `#RRGGBB` colours to set your own targets.
**Reverse tones** swaps where the two colours appear. Use the numeric
0–100% strength to retain fractions. At 0%, the backdrop is exact.

1. Use **Add wave** and **Add oval** to build up to eight shapes. Choose a shape
   by name to change its centre, clockwise rotation, enabled state and tone.
   Set the geometry with the labelled numeric fields. You can also select
   **Canvas authoring mode → Background pattern**, click to place its centre
   and drag the round handle to rotate it.
   Centres use native coordinates. Rotation and wave phase run from zero to
   below 360 degrees. Wave bend starts at 0 px. Wavelength, spacing and oval
   radii start at 0.5 px. Those distances go up to twice the longer native side.
   A wave has 1–4 alternating bands, with feather from 0.5 px to its spacing.
   Oval softness runs from 0.05 to 1. Shape extents can cross the image boundary.
2. Use **Irregularity** or the numeric **Irregularity (%)** to change the
   geometry of waves and ovals. The 0–100% control starts at 0%, which gives the
   original geometry. Higher values vary the spacing of wave bands and let
   portions fade into the backdrop. Oval centres remain editable anchors.
   **Strength** sets the amount of colour applied by the pattern.
3. Choose **Waves**, **Ovals**, **Mixed** or **Abstract** and click **Generate
   pattern**. The first seed depends on the current photo and style. **Next
   variation** advances the seed. **Use this pattern** replaces the draft shapes
   and preserves the colours, strength, irregularity and ON/OFF switch.
   **Cancel** keeps the current draft. Abstract starts with one **Contours**
   shape. Its centre, rotation, radii and softness are editable. The outline
   shows the soft ellipse that contains the tonal regions. Preview shows the
   actual regions. Both tones come from the existing palette. Add waves or ovals
   to combine them with the contours.
4. Select **Pattern ON** with at least one enabled shape. **Preview pattern**
   shows the current native crop as a separate temporary RGB8 image, capped at
   1024 pixels on the long side. If the preview exceeds its 2 GiB estimated
   render budget, select a smaller crop. **Generate pattern**, **Preview
   pattern** and **Apply pattern** require a complete working Result with
   current enabled effects. **Apply pattern** saves the controls in a new
   working revision or reuses the identical revision. For an unaccepted
   working Result, check **Explicitly compare pattern on an unaccepted
   candidate** before applying or turning the pattern off.
5. In **Result**, use **Compare pattern OFF** to view the saved revision without
   its pattern, including while working from prepared guidance. The comparison
   retains Background light, fade, Cloud, Mist/Vapor and Stars, and leaves your
   draft available.
   **Turn pattern OFF** saves only the switch while retaining the saved
   geometry, colours and weight field. **Reload saved pattern** reloads this
   section from the working revision. Use it when the draft is stale
   after a change to the working inputs.

Opaque subject pixels receive no pattern. At partial alpha, the backdrop shows
through the saved matte, including at protected translucent edges. The
underlying foreground, alpha and saved fade target are retained. Black, Gray,
White and transparent diagnostics exclude the pattern.

Native Result uses the saved weight field. **Add margins** copies native Result
and extends its patterned edge. **Match series** evaluates the saved shapes at
the transformed output coordinates, including outside the native image.
Request editable delivery to keep the field and settings, including when OFF.
Keep the native companion with a framed delivery. See the
[saved pattern contract](file-contract.md#saved-background-pattern).

## Stars

Stars adds continuous points and fine stardust to the saved **Result**.
A new automatic pattern mixes sizes and brightness, with occasional rays.
It aims for two to four larger, separated foreground glows on a suitably
sized, unprotected subject at the default Depth. Smaller or more restricted
subjects can receive fewer glows. The halos can cross the silhouette.
The matte blocks rear light at opaque pixels and transmits part of it at soft edges.
Its Surface relief section shapes existing subject colour with one Lift oval
and one Shade oval. Particle depth adds a few soft near/far accents. These are
authored appearance controls; they do not infer a petal surface, reconstruct
detail or correct an unwanted matte. Local exposure and Local texture remain
independent. Use their [exposure](#local-exposure) and [texture](#local-texture)
comparisons when deciding whether the photographed detail needs adjustment.

1. Load the matching complete working view. For Apply on an unaccepted revision,
   check **Explicitly compare Stars on an unaccepted candidate**.
2. Open **Stars**, select **Stars ON**, and set **Number of stars** and **Amount (%)**.
   The first automatic draft chooses a local random seed. You can type a seed
   or use **Next star pattern** to advance the displayed seed, with wraparound
   after 4,294,967,295. The draft keeps its seed during preview, Apply and retry.
   A new pattern clears adjustments to automatic stars and keeps surviving
   placed stars, their adjustments and relief ovals.
3. For depth accents, raise **Particle depth (%)** and select **Near**, **Far** or
   **Both**. Near can strengthen the new foreground glows and add a few open-sky
   accents. Far stays behind the subject.
4. For relief, choose **Lift** or **Shade** in **Oval to edit**, select
   **Add selected oval**, and enable **Surface relief**. Use canvas
   placement/handles, or enter native centre, radii, rotation and softness
   numerically. In the Stars relief authoring mode, arrow keys move the selected
   oval, Shift+arrow keys resize its local radii, and `[`/`]` rotate it by one
   degree. Set Lift and Shade EV independently. **Clear selected oval** leaves
   that role unconfigured. A missing oval never means the entire image. This
   geometry is independent of Background light.
5. Select **Apply Stars**. The current automatic generator stays in use for
   ordinary Apply, including edits that add or move points on a v1 or v2 field.
   A typed seed or **Next star pattern** explicitly selects the current generator.
   Historical revisions reopen with their saved generator and points.
   Inspect matching native crops, then the intended delivery size. **Compare
   Stars OFF** bypasses both stages; **Compare Relief OFF** retains all particles;
   **Compare Depth OFF** retains base stars, placed stars and relief. Only one comparison is
   active at a time. The three comparisons are available on a viewed renderable
   revision with saved Stars ON and no active edge preview, including a qualifying
   historical view. They use the selected saved settings and leave the draft intact.
6. On the matching complete working view with saved Stars ON, use **Turn Stars
   OFF** to disable both stages while keeping the saved settings, points and ovals. The
   candidate checkbox is required only for Apply on an unaccepted base. A different
   pending form remains available. **Reload saved Stars** replaces it with the
   current saved settings. **Rebind pending Stars** keeps pending values when the
   source, native dimensions, alpha and hard protection still match and the saved
   Stars record agrees with the draft's previous binding. Point edits in saved
   placement also require the same registered placement. If a concurrent edit to
   the project drafts prevented automatic rebind, explicit rebind can also use
   the record from that draft's own verified publication. The same source,
   dimensions, alpha and protection checks still apply.

| Control | Initial setting | Meaning and bounds |
| --- | --- | --- |
| Stars ON | OFF | Master for both relief and particles |
| Number of stars | 192 | Integer 0–8192, a stable prefix before clipping/protection/occlusion |
| Amount (%) | 35 | 0–100, controls automatic and placed particles |
| Seed | Chosen on first automatic draft | Integer 0–4,294,967,295 |
| Particle depth (%) | 0 | 0–100; up to four near and twelve far accents in addition to Count |
| Depth placement | Both | Near, Far or Both; switching classes does not move their points |
| Size (%) | 100 | Selected star only. Whole numbers from 25 to 200 scale the core, halo and rays around the original centre |
| Warmth (%) | 0 | Selected star only. Whole numbers from 0 (white) through cream to 100 (warm yellow) |
| Surface relief | OFF | One optional Lift oval and one optional Shade oval |
| Lift EV / Shade EV | 0.2 / 0.2 | Each 0–0.5 EV; at least one positive configured region to enable relief |
| Oval centre | Unconfigured | Native X in [0,width], Y in [0,height] |
| Oval radii | Unconfigured | Each 0.5 px to twice the longer native axis |
| Oval rotation / softness | Per authored oval | [0,360) degrees and 0.05–1 |

Count zero disables the automatic field. Amount zero mutes automatic and placed
particles. Relief can remain visible with either at zero. Depth zero keeps the
base field and its foreground glows. Higher counts preserve the existing
prefix and increasingly add fine dust. Occlusion and hard protection can
reduce the number of visible lights.

### Place or move a star

Choose the working **Result**, or select **Open saved placement for Stars** to
work on the centered view. Select **Add star here**, then click or tap the image.
Black placement padding accepts a Background point. An unprotected subject
pixel suggests **In front**. Set **Star role** before clicking to use an explicit
role, including **Background** behind the subject.
The selected point reports hidden, blocked or unsupported placement.

For keyboard placement, enter **Star X (native pixels)** and **Star Y (native
pixels)**, choose **Star role** or **Suggest from mask**, then select **Set star
position**. Choose a point in **Placed stars** to move or remove it. **Cancel
placement** or Escape ends the armed action. Markers show pending positions.
Apply edits in one **Point view** at a time. A new point-only look starts with
Count zero unless you have already set a Count. Up to 64 points can be saved.
Padding can have negative native coordinates. An in-front point whose support
later disappears stays in the list and renders again when support returns.

### Resize or warm one star

On the complete working **Result**, choose **Select star** and click or tap a
visible star. The same control works in **Saved placement**. For keyboard
selection, enter **Star X (native pixels)** and **Star Y (native pixels)**, then
use **Find star near X/Y**. The nearest match is selected and marked. Use
**Nearby stars** and **More nearby stars** to choose among close matches. The
selected star's type, location and current values appear beside the controls.
You can also choose a hand-placed point in **Placed stars**, including a point
added in the current draft.

Adjust **Size (%)** and **Warmth (%)**, then use **Apply Stars** to see the
changes in the Result. Each adjustment changes that star's emitted light. The
other stars, captured colour, foreground and matte retain their settings and
pixels outside the edited light. **Reset selected star** restores Size to 100
and Warmth to 0. You can adjust several stars before applying, one selection at
a time. A missed lookup leaves pending changes available.

Apply a pending seed, Count or depth change before selecting from the new
field. Comparison views and Results with stale or bypassed Stars do not offer
selection from the image. A smaller Count, hidden depth class or lost foreground
anchor can make a saved adjustment dormant. It returns if the same star returns.
**Next star pattern** and a typed replacement seed clear automatic adjustments.
Restoring the earlier revision restores its field and adjustments.

Lift is tempered near bright linear RGB values, while Shade uses a common
linear RGB gain. These mild controls preserve colour ratios and are not the
same numerical adjustment as ordinary Local exposure. Equal opposing weights
cancel before colour conversion. Zero-alpha and hard-locked native pixels
bypass relief; hard locks also protect particles. Stars changes only Result.
Source, Alpha, Black, Gray, White, transparent views, saved foreground and
captured RGB locks keep their established inputs. Spatial-fade highlight
strength is computed from the foreground before relief.

Apply receipts preserve edits made while processing, including after reloading
the same browser tab with a matching receipt. If the Result changes before a
point's location check finishes, place the point again when prompted. Preparing,
completing a matte, repairing or restoring does not quietly apply a pending Stars draft.
When a changed alpha or protection makes a draft incompatible, reload and
re-enter the intended settings. No Stars action supplies photographic acceptance.
Stars stays with this source project and cannot be exported as a portable
Appearance recipe.

**Add margins** copies the completed native Result exactly into the final
delivery and adds authored light once in the exterior. Automatic stars use
native support.
Its reduced preview samples unchanged and relieved native composites according
to the complete mapped lock footprint, then integrates particles before RGB8
conversion. **Match series** integrates particles over their actual mapped
footprints, including magnification. Resized relief operates on jointly
resampled premultiplied RGB and is an explicit approximation to applying relief
natively before resizing. Native aligned rendering remains the reference for
exact bypasses; thumbnails and lossy viewing files are not pixel-preservation
proofs.

Use **Preview saved placement** to inspect a named member's placed draft.
Its integer translation preserves aligned native overlap and keeps the
mask editable in native coordinates. [Library placement and finals](library.md)

Choose `editable` for a reconstructable final delivery. A Stars-bearing delivery
retains the exact alpha asset, hard protection, settings, pre-relief foreground
and remaining composition operands. Schema-3 Stars uses `requested-result-v15`,
including saved OFF and resets that leave no individual adjustments. Schema-2
Stars uses `requested-result-v14`, including saved OFF. Historical deliveries
retain versions 11–13 according to their saved algorithm and Rim Light presence.
Result finishing uses `result-finish-v1` and records the Stars delivery version as
its upstream version. Keep any framed primary with its native editable companion.

Large Count, broad regions, extreme layouts or extensive review evidence can
exceed the bounded work/memory allowance. The operation fails with its existing
saved work preserved; it does not lower your quality settings automatically.
Reduce the requested count/region/layout or review scope deliberately and retry.
[Stars recovery](troubleshooting.md#stars-recovery) ·
[Saved Stars and exact replay](file-contract.md#saved-stars) ·
[Verification and photographic calibration](validation.md#continuous-stars)

## Cloud

Cloud adds one softly shaped bank across the saved **Result**, after the subject
and backdrop are combined and before Mist or Vapor. It works with the black
backdrop and with saved Background light and Background pattern. Cloud Apply
leaves the source, matte, other effects and photographic acceptance intact.

1. Complete the matte and load the matching current working revision. For an
   unaccepted base, select **Explicitly compare Cloud on an unaccepted candidate**.
2. In **Cloud**, check **Cloud ON**. Set **Cloud amount (%)**, choose **Cloud colour**
   or enter **Cloud colour #RRGGBB**, and adjust **Cloud size (% of shorter side)**.
   Under **Cloud shape and light**, enter native centre and radii or use **Place
   Cloud centre on canvas**. **Next Cloud pattern** advances the seed in the draft
   and wraps to 0 after 4294967295.
3. Use **Clear focal area** to keep a point of detail visible. Check **Use clear
   focal area** and enter the centre and radii or use **Drag clear focal area on
   canvas**. Under **Cloud coverage and clear shapes**, choose **Coverage** to
   confine the bank or **Clear** to clear more detail. Choose **Brush** or
   **Rectangle**, set **Inward feather** and select **Draw selected Cloud shape
   on canvas**. For keyboard
   entry, enter half-open rectangle coordinates or brush points in the labelled
   fields and select **Add Cloud rectangle** or **Add Cloud brush**. Select an
   entry under **Cloud shapes** to highlight it or use **Remove Cloud shape**.
   **Hide Cloud outlines** changes only the canvas overlay.
4. Select **Apply Cloud**. Until then, **Unapplied changes** identifies the pending
   form and Result shows the selected saved pixels. Apply can save the settings
   and area with **Cloud ON** unchecked. A newly applied revision still needs
   photographic review before acceptance.
5. Use **Compare Cloud OFF** to bypass Cloud in the viewed Result while keeping
   the other effects. **Turn Cloud OFF** saves the working revision's Cloud with
   its switch off and retains its maps and any separate pending form. Both Apply
   and Turn Cloud OFF require the matching complete working view. Historical
   revisions remain available for comparison.

| Control | First-use setting | Range and units |
| --- | --- | --- |
| Cloud ON | OFF | One saved layer |
| Cloud amount (%) | 22% | 0–100% peak opacity before the density and clearance fields |
| Cloud colour | Charcoal `#282828` | Picker, six-digit sRGB hex, or swatch |
| Cloud size (% of shorter side) | 28% | 12–100% of the shorter native axis |
| Billow irregularity (%) | 62% | 0–75%. Higher values warp the density field farther. |
| Cloud light variation (%) | 55% | 0–100%. At 0%, the tint is uniform across the bank. |
| Pattern seed | 13 | Whole number from 0 to 4294967295 |
| Cloud centre and radii | Centre at 60% of width and 62% of height. Radii equal width and height. | Continuous native X/Y from 0 to width/height. Radii each run from 0.5 px to twice the longer axis. |
| Clear focal area | OFF. The initial ellipse is centred at the image midpoint, with radii of 15% of the corresponding axis, at least 0.5 px. | Same native geometry bounds as the Cloud ellipse. |
| Coverage and Clear shapes | Empty | 64 shapes total including the focal ellipse, and 8192 brush points total. Brush radius starts at 10 px, capped by the longer axis, with a 1 px minimum. Inward feather starts at 0 px. Both controls use whole native pixels up to the longer axis. |

The swatches are **Black** `#000000`, **Dark charcoal** `#141414`,
**Charcoal** `#282828` and **Cool charcoal** `#20242A`. Custom hex normalizes
to uppercase. Black can darken the subject or a lit backdrop. Against pure black
it adds no visible cloud detail, and **Cloud light variation (%)** has no visible
effect with Black. Fully cleared points, including saved hard locks, bypass Cloud
exactly even at partial or zero alpha.

Reduced RGB8 views are approximate. For an editable delivery, select **Include
complete editable layers at original size** for native or **Include native
editable companion** for either framing mode. **Add margins** copies the native
Result exactly and extends Cloud outside it. **Match series** composites Cloud
at the output size with projected clearance. Keep both folders for a framed
editable handoff and keep the project for later changes in the app. Black and
transparent delivery variants bypass Cloud. Cloud stays with its source project
and is outside portable Appearance recipes.
[Cloud recovery](troubleshooting.md#cloud-recovery) · [Cloud file contract](file-contract.md#saved-cloud)

## Mist

Mist adds a single textured layer over the saved **Result** after the subject and
backdrop are composited. It works offline. The original capture, saved matte and
photographic acceptance stay independent. Source, Alpha, Black, Gray and White
diagnostics keep their existing pixels.

1. Complete the matte and select the current working revision. Use an accepted
   base or select **Explicitly compare Mist on an unaccepted candidate**.
2. Keep **Style → Mist** or choose **Style → Vapor**, then select **Mist ON**.
   For Mist, adjust **Density** and enter a native centre or select
   **Place centre on canvas** and click the image. For Vapor, adjust **Strength**
   and select **Place clear focus on canvas** or enter its native X/Y. Open
   **Pattern and tint** for advanced controls. **Next pattern** advances the seed
   in the draft and wraps after 4294967295.
3. Open **Clear mist** and select **Draw Clear mist on canvas**. Use a brush or
   rectangle. For keyboard entry, set **Inward feather**, enter `x0,y0,x1,y1` in
   the rectangle field and activate **Add Clear mist rectangle**. Select a shape
   in **Clear mist shapes** to highlight it or remove it. **Hide Mist outlines**
   keeps the image visible while hiding the guides.
4. Select **Apply Mist**. The **Unapplied changes** status marks draft edits.
   Result shows saved pixels during authoring. Apply saves the visible settings
   and area even when Mist ON is unchecked.
5. Use **Compare Mist OFF** to view the selected saved Result with Mist bypassed.
   **Turn Mist OFF** saves only the enabled switch from the working revision.
   Both Apply and Turn Mist OFF require the matching complete working view.
   A historical revision remains available for viewing and comparison.

| Control | First-use setting | Range and units |
| --- | --- | --- |
| Mist ON | OFF | One saved layer |
| Density | 22% | 0–100% peak opacity. The slider moves in 0.1-point steps and the numeric field accepts fractional values. |
| Mist tint | `#8C9192` | sRGB colour picker or six-digit hex |
| Wisp size | 22% | 4–60% of the shorter native axis, with a 16 px minimum wavelength |
| Wisp stretch | 2× | 1–5× along Direction |
| Direction | 25° | 0° to below 360° clockwise from native X |
| Centre | Native image midpoint | Continuous native X/Y inside the image rectangle |
| Radii | 60% of native width and height | Each from 0.5 px to twice the longer native axis |
| Coverage softness | 72% | 5–100% of the radius feathers inward |
| Pattern seed | 1 | Whole number from 0 to 4294967295 |
| Clear mist | Empty | Up to 64 shapes and 8192 brush points total. Brush radius starts at 10 px, capped by the longer native axis, and ranges from 1 px to that axis. Inward feather starts at 0 px and ranges up to that axis. |

For **Vapor**, Strength starts at 74% and has the same 0–100% range and precision
as Density. Clear focus starts at the native image midpoint. The field is fully
clear within 12% of the shorter native axis from the focus and feathers out to
27.7%. Its default tint is `#414849`, bank direction is 55° clockwise from native
X and seed is 14. Fine wisps run across the bank. Changing the bank direction
turns both the bank and its wisps. The wisp size, stretch and coverage ellipse
controls apply to the Mist style. A dense dark bank can subdue subject contrast
as it crosses the frame. Pair it with [Fade into background](#fade-into-background) when a stem
or selected petal needs to recede farther. Clear mist shapes are shared when
switching styles. Apply saves the selected style. Applying Vapor to an older
Vapor revision uses the finer pattern. The older revision retains its saved look.

A fully cleared point preserves the incoming Result exactly. Saved locks are
fully clear, including locks on partially transparent or zero-alpha pixels. A stale
form stays visible. **Rebind pending Mist** keeps its settings and shapes when
the capture, native dimensions, saved Mist and hard protection match its former
base. **Reload saved Mist** replaces the pending form with the current saved
settings and area. [Mist recovery](troubleshooting.md#mist-recovery)

Choose **Include native editable companion** for editable framed delivery or
**Include complete editable layers at original size** for native delivery.
**Add margins** copies the native RGB16 rectangle exactly and extends Mist over
the padded backdrop. **Match series** composes Mist at the output size using the
projected clearance. Keep both folders for an editable framed handoff. The
reduced series preview is approximate. Black and transparent variants bypass
Mist in every mode. [Saved Mist contract](file-contract.md#saved-mist)

## Add presentation margins

In the local review window, open **Framing and margins** and choose **Add margins**.
Enter nonnegative whole
pixels in **Left**, **Right**, **Top** and **Bottom**. **Set all sides** copies the
Equal margins value to all four fields. **Centre image** redistributes the existing
horizontal and vertical totals; an odd extra pixel goes Right or Bottom. It centres
the original image rectangle, not a detected subject. Adjust individual margins
to place the photograph manually; margins cannot recover a cut-off leg or petal.

**Preview framing** uses the selected complete saved revision. Its separate canvas
is a sampled RGB8 layout view, at most 1600 pixels along the long edge, with no
upscaling. It does not display unsaved appearance edits. Changed fields or revision
make the previous preview stale; click Preview again. Keep native views for detail
inspection and all guide/brush coordinates.

**Save margins** explicitly writes this source's preset. Typing, previewing and
**Reset margins** never save it. Reset sets local zeros; **Reload saved margins**
replaces only the framing form. Polling and framing actions preserve unrelated
unsaved guidance and appearance controls. An absent preset means zeros without
creating a file. See recovery below for invalid, stale or uncertain saves.

**Export framed accepted result** and **Export framed draft** use the visible
validated margins, including unsaved edits. They do not silently use or save the
preset. Black and transparent checkboxes independently add alternatives in the
framed output geometry. **Include native editable companion** adds a separate
folder with full native layers; keep both folders for portable editing.

The CLI also creates a separate framed delivery from explicit margins:

```sh
.venv/bin/blackmask export PROJECT --margins 120 180 80 80
.venv/bin/blackmask export PROJECT --margins 120 180 80 80 --framed-transparent
```

The four numbers are **left, right, top, bottom**, in native pixels. They must be
nonnegative integers. For a saved unaccepted revision, add
`--revision rev-NNN --draft`. Omit `--margins` for the existing native export;
`--margins 0 0 0 0` deliberately creates a separate compact presentation.

The command reports the delivery directory, output dimensions and the native
image's rectangle inside the canvas. `result_rgb16.tif` retains the native result's
processed sRGB samples exactly. `result_RGB8_VIEW.png` is an 8-bit viewing copy;
the optional `transparent_RGBA8_VIEW.png` has 8-bit alpha and transparent margins.
The compact bundle includes the frozen recipe, manifest and readable description.
Keep the local project or add `--variant editable` to this same margins command
for a native editable sibling. The presentation's manifest binds that sibling and
freezes its margins; the editable operands retain native coordinates.

Margins extend the saved backdrop's edge and corner colours. Enabled Cloud
extends across the margins before any enabled Mist, which uses its native field
and boundary clearance. Wide margins may
show bands; inspect the resulting composition in a suitable colour-managed viewer.
The photograph is neither resized nor stretched. Original editing coordinates
stay native: the presentation merely places their origin at `(left, top)`.
Framing an accepted revision does not separately approve the composition.
The accepted export button uses the current accepted revision; the draft button
uses the current working revision. The preview uses the revision selected in the
viewer, which can differ from either export target. Check the returned revision
and draft label when comparing deliveries. See
[limits and recovery](troubleshooting.md#framed-export-recovery).

## Match a fixed-size series

Open **Framing and margins → Framing mode → Match series**. First select the
complete saved result in **Compare revision**. This mode uses that selected revision's saved
foreground, alpha and appearance. Unsaved native appearance controls are not rendered.
Switching modes retains both forms' unsaved values and clears their preview; it
does not save, calculate a new preview or export anything.

The first-use settings are editable examples:

| Control | Units and initial value |
| --- | --- |
| Preset name | 1–80 Unicode characters; initially `Portrait series` |
| Output width / Output height | Whole pixels; initially 4000 × 5000 |
| Side margins | Percent on **each** side; initially 15.0%; numeric field and linked slider |
| Minimum top/bottom | Percent of output height on **each** side; initially 5.0% |

Margins range from 0.0% to 45.0%, in 0.1% steps. Output axes are at most 32768
pixels and the canvas at most 100,000,000 pixels. The subject is centred with one
uniform scale. Side margins set the width target; a tall subject is limited by the
vertical clearance and therefore has wider side margins. The image is not stretched,
rotated or cropped to force a match. Equal size does not guarantee equal visual weight.

Choose **Preview framing** and optionally **Show subject bounds**. Status reports
the actual four geometric margins, whether height limits the fit, enlargement and
source-edge contact. Every alpha value greater than zero participates, including
faint disconnected hairs or stray pixels. The outline describes those original mask
bounds; filtered support can extend beyond it. Correct unwanted alpha explicitly in
the native mask workflow. Framing cannot restore already clipped anatomy or invent
detail. Enlargement adds no captured detail, and reduction can make fine features
subpixel or invisible.

The separate preview has a long edge of at most 1600 pixels. It is a reduced RGB8
approximation, not the final TIFF or a native editing surface. Changing settings,
revision or mode clears stale preview pixels. Inspect fine detail in the native
view and inspect the final TIFF in a suitable colour-managed viewer.

Match series regenerates the selected revision's saved **Background** recipe at
the final output dimensions. This produces a continuous fixed canvas and changes
the backdrop beneath partial-alpha edges too. It differs from Add margins, which
extends saved edge pixels. Legacy revisions without a background recipe use black.
Series presets do not override background colour; use the existing Background
workflow to save that appearance in each photo first.

**Save for this photo** saves a complete source-bound settings snapshot;
**Reload saved series settings** replaces only this form with its saved snapshot.
Typing, previewing and exporting never save settings automatically. If a save
reports uncertain durability, retain your edits and explicitly reload before the
next save. Other native guidance/effect forms remain independent.

For manual reuse across photographs:

1. Choose **Download preset file**. This initiates a browser download of
   `series-framing-preset.json`; confirm the file in your browser. It contains only
   the name, output dimensions and margin settings, as described in the
   [portable JSON contract](file-contract.md#fixed-size-series-settings-and-deliveries).
   It contains no photograph, source identity, image path, mask or appearance data.
2. Open another saved photo project and choose **Load preset file**. Select that
   JSON file. A valid file changes only the local series form; cancellation or an
   invalid/oversized file leaves the form unchanged. The metadata limit is 16 KiB.
3. Select that photo's complete revision, preview its fit and save for that photo
   only when desired. A later change to the portable file does not alter either
   photo's saved snapshot or prior exports. There is no global preset catalog.

**Export selected accepted result** requires that the visible selection is still
the current accepted revision. **Export selected revision as draft** always produces
a DRAFT delivery, including when its selected source is accepted. Both use the visible
validated settings, including unsaved edits, and identify the actual selected revision;
neither substitutes the working/accepted pointer silently or accepts the composition.
The transparent checkbox adds a straight RGBA8 viewing copy.

The equivalent explicit CLI operations are:

```sh
.venv/bin/blackmask export PROJECT --series-preset SERIES.json
.venv/bin/blackmask export PROJECT --series-preset SERIES.json --framed-transparent
.venv/bin/blackmask export PROJECT --series-preset SERIES.json --revision rev-NNN --draft
```

The flag is mutually exclusive with `--margins`. Without either flag, the existing
native export behavior applies; project series settings are never loaded implicitly.
The CLI accepts a bounded regular JSON file and rejects symlink aliases.

Each compact delivery contains `result_rgb16.tif`, `result_RGB8_VIEW.png`,
`recipe.toml`, `README.txt` and `manifest.json`, with independent optional
black TIFF/PNG and `transparent_RGBA8_VIEW.png`, beneath a distinct
`exports/rev-NNN[-DRAFT]-series-framed-<identity>/` directory. TIFF is processed
sRGB RGB16 with resampled samples; PNGs are reduced-precision views. Transparent
RGB is straight, with zero RGB wherever quantized alpha is zero. Retain the native
editable project, masks, original capture and accepted dependencies independently.
For an editable handoff, add `--variant editable` to the Match series command or
select **Include native editable companion**. Keep the native sibling and this
presentation together; its manifest freezes the chosen settings and byte binding.
Match series applies Stars relief to the subject before composing it with the
backdrop. After composition it applies Cloud, Mist/Vapor and Stars particles
in that order when enabled. The native companion retains the Cloud and Mist
maps and settings and the [native Stars editable operands](file-contract.md#projection-admission-and-editable-delivery).
Repeating an intact delivery validates its files and current source/revision
authorization and skips final composition and staging. Building the request
can still require rendering the saved foreground selection.
See [preservation and recovery](troubleshooting.md#series-framing-recovery).


## Surface texture and Film grain

Both switches start OFF. Choose **Entire image**, **Subject** or **Background**
for each effect. Subject and Background weight the change by the saved matte
and its inverse, including the partial values at edges. Use a feathered brush
or rectangle in **Clear texture** or **Clear grain** to reduce that effect in
a region. Saved RGB locks always take precedence.

**Surface texture** starts with **Fine paper**, **Amount** 15%, **Soft light**,
**Scale** 100%, **Rotation** 0°, and **Position X/Y** 0 native pixels. Amount
is 0–100%, Scale is 25–400%, Rotation is clockwise from 0° to below 360°, and
each position is within ± twice the longer native dimension. At 100%, one tile
sample spans one native pixel before rotation. Soft light preserves exact black
and white. **Screen** can intentionally lift black toward charcoal. To supply a
material, choose one opaque grayscale PNG8 or PNG16 with identity orientation
or no orientation metadata. The limits are 8 MiB encoded, 2–4096 pixels on each
axis and 4,194,304 pixels total. A successful Apply stores a canonical copy in
the project. Cancelling a replacement after its upload starts returns to the
revision’s saved material or Fine paper.

**Film grain** starts at **Amount** 15%, **Size** 1.5 native pixels,
**Roughness** 40%, and **Seed** 1. Amount and Roughness range from 0–100%,
Size from 1–8 native pixels, and Seed from 0–4,294,967,295. **Next variation**
increments the draft seed and wraps at the end. Grain changes the RGB16 Result.
The existing RGB8 background dither still controls only conversion to RGB8.
Local texture remains the separate control for captured detail.

**Tonal blending** offers **Shadow cutoff**, **Shadow fade end**, **Highlight
fade start**, and **Highlight cutoff** in ascending order from 0–100%, with
0.1 percentage-point steps. **All tones** is 0, 0, 100, 100 and is the Surface
default. **Protect extremes** is 0, 8, 90, 100 and is the Film grain default.
Both read the brightness of the same scene before either finish. Use **Show
affected area** to inspect target, tone and clearance weighting without Amount.

**Preview** is optional. Only one finishing preview runs at a time. Inspect
fine grain at 100% and at sharing size. Reduced
previews approximate the native view. **Apply** saves the selected effect.
Applying to an unaccepted revision requires the explicit candidate checkbox.
**Compare saved effect OFF** shows the saved Result without that one effect.
**Turn OFF** makes a saved change and retains its settings and material.
An unchanged effect can rebind a pending draft to a new working revision with
**Use draft with current revision**. Preview and candidate opt-in need to be set
again after rebinding.

Source, Alpha, Black, Gray, White and BASE diagnostic panels, plus Black and
transparent export alternatives, are delivered without Surface texture and Film
grain. The primary Result includes both saved finishes. Appearance recipes omit
these controls and use the complete Result for an optional thumbnail.
[Saved finishing and replay](file-contract.md#saved-result-finishing)

## Reuse appearance settings

Open **Appearance recipes** in the local viewer. Choose a complete saved source
revision, give the recipe a name, and check each setting you want to save. The
labels show saved ON/OFF status; even an OFF effect needs explicit selection.
Pending form edits and the current editable recipe are excluded. For fade-shape
defaults, choose one saved oval or arc. Choose only one of inward shading,
fade-shape defaults or **Editable oval and arc layout** in one file.

**Include a small source-photo reference** is unchecked. If selected, the file
contains a sanitized RGB8 thumbnail of that revision's saved Result, including
its saved background and effects. It contains photographed content: keep it local
or share only deliberately. It is not a target preview or an editable source.
**Save recipe file** initiates a browser download; check that the file was saved.

On another photo, choose **Open recipe file**, inspect the name, included values
and optional reference, then select the sections to load. All selections start
unchecked. Loading scalar sections changes controls only. It preserves effect switches, masks,
areas, protection, both fade-reduction drafts, source development, framing and
acceptance. Confirming replacement affects only the selected unapplied scalar
settings; Cancel keeps them. The portable [file contract](file-contract.md#portable-appearance-recipes)
defines the accepted fields and limits.

Widths scale by the maximum side of the saved nonzero-alpha subject bounds,
including faint pixels. They remain fractional native pixels. A missing/empty
matte or an out-of-range width makes that section unavailable; independent
sections remain usable. Fade-shape defaults require an explicit current target
shape, change only transition width, strength and highlight preservation, and
never create geometry or enable its switches. Recover a stale spatial draft
before loading these defaults.

For a file containing an editable fade layout, choose **Add arcs** or **Replace
layout**, then **Preview placement**. The separate magenta outlines show proposed
geometry; they do not render the target appearance or change its draft. Cancel
discards the proposal. Add retains the target oval, highlight setting and arc
group switch. If that group is OFF, imported arcs stay invisible until you
explicitly turn it on. Replace imports the oval, arcs, their internal switches
and highlight setting; it always asks for confirmation. Both retain the target
master switch, protection, reduction drafts and candidate comparison choice.

**Load layout into draft** installs editable shapes in the normal Fade controls. Each
imported arc has a fresh identity. **Undo import** restores the previous
draft exactly while the target, recipe and controls remain unchanged; subsequent
edits, selections, mode changes or Apply invalidate that Undo. Use ordinary
**Apply fade shapes** to save the layout, then the usual revision Restore for
recovery after Apply. The source recipe and source project are not needed to
reopen, edit or export the saved native result.

Layout geometry uses one subject-relative scale in both axes, preserving angles
and bends. An empty matte or a shape outside native limits blocks the proposal;
shapes are not silently fitted or dropped. To reuse just values instead, choose
an explicit source oval/arc under **Portable shape for settings only**, select a current
target shape, and use **Use settings only on the selected target shape**. This transfers only transition
width, strength and highlight preservation, leaving target geometry and switches.

Apply effects individually through their existing controls. For example, after
loading Shadow fade, exposure and shading, Apply Shadow fade first. The recipe
preview and other loaded values remain visible, but their bindings become stale.
Use **Reload exposure settings** before applying exposure, then **Reload shading
settings** against that new revision. Review each result; a loaded recipe never
supplies photographic acceptance.

Exposure and Shadow area/protection drafts have independent bindings. Reloading
their recipe values does not make an older area safe to apply. A stale area blocks
replace-area Apply; amount-only Apply uses the current saved area and preserves
the older draft. Use the section's **Reload saved area** control to recover it
explicitly, or re-author against current inputs. The main Reload discards pending
controls explicitly; saved revisions remain recoverable through Restore.

Background variation accepts fractional percentages: saved `0.125` appears as
`12.5%` and survives a colour-only edit. Synchronizing the slider does not round
the number; moving the slider deliberately sets its chosen percentage. Closing
the recipe preview leaves already loaded values in their controls.

## Local sharpening

Use Local sharpening to enhance existing captured detail in hair, feathers, petals,
fabric, eyes or translucent regions. It cannot restore missed focus or remove
captured contamination. Start gently and inspect at native scale.

1. Select the current complete revision and **Canvas authoring mode → Local
   sharpening area**. Draw Apply regions with Brush or Rectangle, or enter numeric
   rectangle coordinates. Brush radius and inward feather use native pixels.
   Add hard Protect regions around areas that must remain exact.
2. Set **Amount** (0–100%), **Detail size** (Gaussian sigma, 0.5–8 native pixels;
   distinct from brush radius), and **Noise guard** (0–2% linear luminance).
   Defaults are OFF, 0%, 1 pixel and 0.1%. Noise guard suppresses small differences;
   it is not a denoiser. Larger radii affect wider structures.
3. **Apply / replace sharpening area** replaces the whole adjustment. **Apply
   sharpening amount to saved area** uses the saved geometry and current settings.
   Pending area edits and unrelated effect drafts remain separate. On an unaccepted
   draft, explicitly enable candidate comparison.
4. **Compare Local sharpening OFF** retains cleanup, exposure, Local tone curve, Local texture, Shadow fade,
   shading/spatial fade and background, recalculating downstream RGB from the
   unsharpened input. Source and alpha stay unchanged. Compare creates no revision.
   Inspect black, gray and white diagnostics for halos or noise amplification.
5. **Reset Local sharpening** saves OFF / 0% and retains recoverable operands.
   Changed alpha makes enabled sharpening stale; rebuild the whole area or Reset.
   A new saved RGB lock preserves its selected pixels exactly and changes the
   filtering context for neighboring unprotected pixels. Inspect that boundary.
   Restore retains prior revisions and never grants acceptance.

One settings tuple applies to all authored regions. Cleanup changes recompute
sharpening from the current cleanup-selected input; repeated Apply does not compound
it. Overshoot guards limit new luminance extrema, but do not guarantee invisible halos.

For portable editing, explicitly request editable export. It includes the unsharpened
cleanup-selected RGB and independent support, protection, alpha, settings and authored
area. Replay sharpening, exposure, Local tone curve, Local texture, Shadow fade, then shading/spatial fade and
alpha/background composition. Selected foreground already includes sharpening;
do not apply it twice. Framed and match-series exports bind a complete native companion:
keep both folders together. See the [saved contract](file-contract.md#optional-local-sharpening).
New sharpening records require the updated application; retain pre-feature projects
and exports for older applications. Photographic acceptance remains your decision.
