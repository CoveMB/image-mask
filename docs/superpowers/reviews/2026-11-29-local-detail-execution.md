# Local detail execution record

Date: 29 November 2026, America/Toronto.

Scope: [Local Texture and Local Exposure plan](../plans/2026-11-28-local-detail.md)
and its [design](../specs/2026-11-28-local-detail-design.md).

The supported-native engineering gate, bounded photo trials and editable
delivery verification are complete. The historical-view authoring fix below
is the production change in this branch.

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

## Native input status at the original checkpoint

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

## Native continuation, 30 November 2026

### Supported engineering gate

The worktree started at PR #56's published checkpoint, `e64c52d`. The
application code and tests ran on ARM64 macOS 27.2.1 with Python 3.12.14.
All 41 locked package versions matched the installed environment. The six plan
modules passed **199 tests** and `tests/test_viewer_page.py` passed **203 tests**
in the same unmodified native run, with zero failures and zero skips
(140.69 seconds). The native platform and disk-space checks were active.

A separate local run in sandboxed Chrome 158.0.8127.37 drove the shipped viewer
on the isolated photo copies. The flower's historical-view keyboard check
rejected a new Protect rectangle and kept the working pending rectangle.
The native tests retain coverage of both the keyboard Apply and pointer Protect
regressions.

### Trial baselines and visual findings

The local standalone flower archive opened at `rev-010` with acceptance unset.
The selected managed butterfly bundle opened at its accepted `rev-010` in a
separate library with explicit storage configuration. A dragonfly bundle used
the newer managed source record added on main and was incompatible with this
PR checkpoint. The butterfly supplied a complete compatible insect baseline.
The original archive, original captures, managed source bundle and saved flower
guidance draft were verified unchanged. Both baselines remain recoverable.

Each 3072 × 4080 project received one Texture candidate at 25% strength, 4 px
detail scale, 0.05% grain guard and 100% highlight protection. A feathered area
followed the flower's right petal ridge or the butterfly's upper wing markings.
Hard Protect rectangles held a highlight and a partial-alpha edge in each crop.
The saved `rev-011` Texture-OFF foreground matched the baseline exactly.
The Texture change offered little visible benefit in either 828 × 1100 whole
frame. Native Black, Gray and White crops showed little additional separation
in the petal ridge or the grainy butterfly scales.

The Exposure candidate lifted the shaded fold or darker wing markings by
+0.1 EV, using feathered Apply and hard Protect. With Texture held active,
the saved review for `rev-012` reported:

| Trial | Clipped pixels | Eligible pixels | Baseline metric |
| --- | ---: | ---: | --- |
| Flower | 56,897 | 283,231 | Unavailable |
| Butterfly | 54,445 | 380,703 | Unavailable |

The flower's brightened surroundings made the hard edge around a protected
spot visible. On the butterfly the lift gave little whole-frame benefit and
brightened the noisy wing detail.

### Saved area, comparison and replay

In Chrome, applying Texture left the pending Exposure area intact and visibly
stale. The viewer blocked stale replacement before submitting it, and explicit
area reload restored the saved state. Exposure amount-only Apply kept the
pending area and produced bit-identical selected RGB16 and A16 at `rev-013`.
Reset produced OFF / 0 EV at `rev-014`, retained the saved area and kept
Texture active. The copied projects' acceptance pointers stayed unchanged.

Each effect preserved protected RGB16 at its input stage, including a
nonzero partial-alpha sample inside the feathered support. The complete A16
plane stayed exact. Texture OFF retained Exposure. Exposure OFF reproduced
the saved Texture-only foreground by recomputing Texture and the flower's
later Shadow fade from the unexposed input. Both comparisons kept saved
settings and revision identity.

Fresh Chrome sessions reopened both `rev-012` comparison candidates and
returned byte-identical Black crops for both independent OFF views. Each
candidate has a labelled 3072 × 4080 native editable draft and a
3264 × 4272 Add margins draft bound to its verified native companion. The
native operands replayed Exposure once, then Texture once and the flower's
saved Shadow fade once, and reproduced the selected RGB16 foreground and
exact A16. Areas, support, hard protection, settings and pre-effect RGB16
are retained separately. The private trial receipts hold the native crop
coordinates, revision bindings and matching diagnostic files.

### Author's decision and merge verification

The author chose OFF for both controls on both photos. In each isolated copy,
`rev-015` keeps Exposure at OFF / 0 EV and disables Texture. The RGB16
foreground, complete A16 and full-frame Result preview match `rev-010`
exactly. Both saved effect areas and the pending guidance are recoverable,
and both copies retain their original acceptance pointers. The `rev-012`
editable drafts remain available for comparison.

GitHub's proposed merge `653489b` combined `main` at `45a8269` with PR #56
at `17b3da9`. The six plan modules and the full viewer-page module passed
**402 native tests** with zero failures or skips (195.81 seconds).
