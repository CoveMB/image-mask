# Local detail execution record

Date: 29 November 2026, America/Toronto.

Scope: [Local Texture and Local Exposure plan](../plans/2026-11-28-local-detail.md)
and its [design](../specs/2026-11-28-local-detail-design.md).

The plan is not fully complete. Its supported-native engineering gate and
photographic calibration remain open. A demonstrated Local exposure viewer
defect was corrected under Task 5. Local texture and Local exposure already
exist; this work adds no control, setting, adjustment slot, recipe section or
saved format.

## Baseline and scope

The attached plan was written against `5c27853`. Execution started from current
`main`, `c96c97be32d89bf151f85fe727a8212d2919b064`, which includes merged
Continuous Stars PR #55. No open pull requests were found at entry. Stars and
selective rim-light implementation are outside this workstream.

## Demonstrated viewer defect

With a newer working revision selected in project state, display an older
revision's Black view and add a Local exposure rectangle. Previously, the
area acquired the newer working revision's identity. Switching the display
back to that newer revision then allowed Apply to submit the historically
authored coordinates without stale-area recovery.

Independent review reproduced the incorrect outgoing request twice in the
shipped JavaScript page harness. The shared area-authoring function guarded
Local texture and Local tone curve against historical views, but omitted
Local exposure. This is an authoring identity failure, independent of effect
math. It does not establish that a photograph was actually changed incorrectly.

The correction checks the displayed revision at the shared exposure-area append
boundary, before constructing a shape, changing a draft binding or replacing
pending values. Both pointer and keyboard authoring give the existing recovery
instruction to choose the working revision. Returning to that view preserves
the pending area and EV and allows their normal submission. Amount-only Apply
and Reset are unchanged.

Two regression cases execute the shipped page handlers: a keyboard Apply
rectangle and a pointer Protect brush. Both failed on the baseline because the
outgoing replacement included historical geometry, and both passed after the
guard. The workflow now explains the working-view requirement. The file
contract and connected comparison instructions also name Local texture in the
Exposure OFF recomputation order, matching the existing renderer.

## Engineering evidence

The plan's exact six-module command ran on Python 3.12.14, Linux x86-64:

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_exposure.py tests/test_texture.py tests/test_texture_project.py tests/test_texture_viewer.py tests/test_texture_delivery.py tests/test_appearance_recipes.py
```

- With the default temporary filesystem: **127 passed, 72 failed, no skips**.
  The fixture failures reached the unchanged 10 GiB free-space reserve.
- With temporary storage on the larger workspace filesystem: **127 passed,
  72 failed, no skips**. All fixture failures then reached the intentional
  `Exclusive revision publication requires supported native macOS` guard.
- A separate baseline diagnostic using the already documented, temporary
  Linux test adapter passed **199 tests, no skips**. The adapter uses
  `renameat2(RENAME_NOREPLACE)` and read-only `/proc/locks` observation, requires
  an explicit process opt-in, and confines substituted operations to pytest's
  temporary tree. The disk reserve and production code remain unchanged.
- The existing exposure/reused-completion page selection passed **30 tests**
  directly, without the platform adapter. Two supplementary page scenarios
  also retained the other control's exact area/settings/candidate drafts after
  Exposure or Texture Apply, marked them stale, and rejected stale Apply.
- On the correction, the expanded shipped-page selection passed **261 direct
  handler tests**. Four mixed HTTP/project-fixture cases stopped before page
  execution at the same macOS publication guard on baseline and corrected code
  after using the larger temporary filesystem. Ruff, Python formatting,
  JavaScript syntax, changed-document anchors and whitespace checks passed.
- A separate synthetic stage probe preserved exact incoming RGB16 at a saved
  faint lock with A16 = 1 and a protected pixel with A16 = 26000, while both
  effects changed neighboring pixels. The full alpha plane stayed exact.
- A combined Exposure, Curve, Texture and Shadow fade diagnostic checked each
  independent OFF result against a once-per-stage RGB16 reconstruction and the
  matching HTTP Result/Black/Gray/White/Alpha crops. State and file inventories
  stayed unchanged during comparison. Separate pre-exposure and pre-texture
  operands replayed the native and Add margins editable outputs exactly,
  including the bound native companion and protected partial-alpha samples.
- The settled correction passed **402 tests, no failures or skips**, using the
  confined synthetic Linux adapter: the plan's six modules plus the complete
  `tests/test_viewer_page.py` module. This includes the four mixed project/page
  cases and both new regressions. This supplemental pass does not replace the
  supported-native gate above.

These results distinguish shipped-page JavaScript with synthetic DOM/transport,
image-kernel checks, and synthetic saved-project diagnostics. They do not prove
Darwin publication or lock observation, real-browser interaction, model
inference, or photographic quality. The complete repository suite was not run
for this scoped workstream.

## Independent review

The initial independent contract review supplied the reproducible historical
authoring defect. A separate reviewer inspected the committed correction,
regression evidence, connected event handlers and comparison dispatch. It
approved the conditional defect correction for spec compliance and code
quality, with no actionable findings. These code-level conclusions leave the
native and photographic acceptance work below open.

## Native input status

One complete authorized standalone flower archive was found. Read-only checks
with the current checkout accepted its saved project state, selected complete
revision, developed RGB16, foreground RGB16, base alpha, matte locks and saved
effect operands. The original archive, original capture and every extracted
file matched their hashes before and after inspection. Human acceptance was
unset and remained unset. No effect action or export was run on this photo.

The available insect reference packs contain rendered images and masks, but
lack a complete saved Image Mask project and its revision/effect dependencies.
They cannot establish the plan's insect baseline. No photograph or private
evaluation asset is part of this change.

## Remaining acceptance work

| Plan task | Status and remaining evidence |
| --- | --- |
| 1. Establish baseline | Current checkout, workflows, environment failures and read-only flower compatibility recorded. Supported-native gate and complete insect baseline remain required. |
| 2. Calibrate Local texture | Pending supported macOS runtime and complete flower/insect trials: retained baseline, at most two candidates, identical native crops and intended delivery size, protected stage samples and human disposition. |
| 3. Calibrate Local exposure | Pending the same native trials: signed-EV area comparisons with Texture retained, saved clipping/eligible counts, pending-area retention, reset and noncompounding checks. |
| 4. Evidence and recovery | Pending native reopen/OFF comparison and complete native plus framed editable replay on the selected photographs; user photographic judgment remains required. |
| 5. Close or isolate defect | Historical-view exposure authoring was reproduced and corrected with failing-then-passing regression cases. This conditional correction does not close incomplete photographic calibration. |

Resume with the unchanged commands and controls in the approved plan on a
supported macOS installation, using authorized copies of the complete flower
and insect bundles. Keep each accepted result and pending drafts. The Linux
test adapter is not a way to operate on those photographs or satisfy the native
acceptance gate.
