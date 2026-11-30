# Local Texture and Local Exposure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Verify and calibrate E1 Local texture and E2 Local exposure on native photographs and isolate any demonstrated existing-control defect.

**Architecture:** Use the existing local viewer, immutable revision lifecycle and editable exports on authorized project copies. Use existing synthetic tests to establish behavior, then perform independent OFF comparisons for photographic judgment. A proven contract failure gets the smallest correction in its owning module.

**Tech Stack:** Existing Python `>=3.12,<3.13`, NumPy, SciPy, Pillow, pytest, local HTML/JavaScript viewer and TIFF/PNG output.

**Spec:** [2026-11-28-local-detail-design.md](../specs/2026-11-28-local-detail-design.md)

**Baseline:** `CoveMB/image-mask` main `5c278532938f7e851f7e38cfbdf4e99b8f9e88bc`, checked 28 November 2026, America/Toronto.

## Global Constraints

- Use the actual saved source, matte, alpha and effect stack throughout.
- Keep the current accepted revision, keep other effects and their pending drafts, and record any downstream recomputation.
- This workstream adds zero settings, portable recipe sections, saved formats or adjustment slots.
- Compare a retained baseline with at most two candidates per control in each bounded assisted cycle. Stop on ambiguity, visible regression or lack of improvement. A user judges the photograph.
- Keep private captures and crops outside Git. Generate no concepts as part of this work. A preexisting labelled concept can guide composition only.
- Run native work once the execution and real-photo scope are authorized. This planning handoff contains no app run, test run or real-photo write.

## Review Focus

1. An unrelated pending draft can become stale after Apply. Keep it visible, preserve its values and use the normal stale-binding recovery (Tasks 1 and 3).
2. A faint lock or protected partial-alpha pixel must remain exact at the selected effect stage. Inspect the silhouette without conflating downstream composition (Task 2).
3. Exposure Compare OFF must retain enabled neighboring effects and recompute their inputs correctly. Texture Compare OFF must retain ordinary exposure (Tasks 2 and 3).
4. Grain, edge halos and channel clipping can create apparent detail. Review at native scale and in the intended output (Tasks 2 and 3).
5. Reload and editable native/framed replay must retain the selected result and separate the effect inputs (Task 4).

---

## Source ownership

Default deliverables are calibration evidence and a disposition for each control. Existing source remains the baseline. If Task 5 finds a reproducible bug, use the smallest owning path.

| Concern | Sources and existing evidence |
| --- | --- |
| Area math and image kernel | `src/blackmask/exposure.py` (`rasterize_effect_area`, `apply_exposure`), `src/blackmask/texture.py` (`apply_local_texture`), `src/blackmask/guidance.py` (`rasterize_regions`). Tests in `tests/test_exposure.py` and `tests/test_texture.py`. |
| Draft identity and lifecycle | `src/blackmask/ui/review.html`, `src/blackmask/viewer.py`, `src/blackmask/effects.py` (`select_post_exposure_foreground`), `src/blackmask/project.py`. Tests in `tests/test_texture_viewer.py`, `tests/test_texture_project.py`, and `tests/test_exposure.py`. |
| Export and repeatability | `src/blackmask/export.py` (`saved_layers`), `src/blackmask/recipe.py`, `src/blackmask/appearance_recipes.py` (`SECTION_FIELDS`). Tests in `tests/test_texture_delivery.py`, `tests/test_exposure.py`, and `tests/test_appearance_recipes.py`. |

### Task 1 — Establish the saved baseline

- [ ] Recheck the execution checkout and read the two current workflow sections. For a managed project, copy the authorized full bundle to `<trial library's configured destination>/Photos/<frozen photo name>/`, open its `project/` child and pass the matching explicit `--config FILE`. This path is checked by `validate_library_project` in `src/blackmask/library.py`. Use an authorized standalone project copy when working with a standalone project.
- [ ] In each copy, record the developed identifier, accepted and working revisions, mask status, enabled effects, pending settings/areas, and one native crop plus intended output size per photograph. Record which original captured detail warrants each trial.
- [ ] Run the existing engineering checks. Expect an exit status of zero, and report any prerequisite-gated skip. If this gate fails, preserve the failure and diagnose before moving to a photographic trial.

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_exposure.py tests/test_texture.py tests/test_texture_project.py tests/test_texture_viewer.py tests/test_texture_delivery.py tests/test_appearance_recipes.py
```

### Task 2 — Calibrate E1 Local texture

- [ ] Author one feathered Apply area on a captured petal ridge and one on captured insect detail, separately in each project. Keep hard Protect areas on selected glints, hairs and wing details where appropriate. Start at the documented default detail scale and choose a restrained nonzero strength. Review an alternate scale or amount if the first response merits comparison.
- [ ] Record each saved setting and compare **Local texture OFF** on the identical crop, with marks hidden and earlier exposure unchanged. Inspect Black, Gray and White diagnostics, native highlights, weak fine grain, and intended delivery size. Check a held-out partial-alpha protected pixel at the incoming RGB16 stage and keep A16 exact when measurable through the editable operands. Existing coverage includes `test_texture_paste_boundary_copies_exclusions_and_bounds_alpha_outlier` and `test_texture_viewer_off_recomputes_downstream_effects_without_a_write`.

### Task 3 — Calibrate E2 Local exposure

- [ ] Author a feathered Apply area for one documented lift or burn on each project. Protect critical glints and fine edges. For a mild lift, compare the source-guided +0.1 EV example and retain the same support when trying a different amount. Compare **Exposure OFF** while keeping E1 and other saved settings fixed.
- [ ] Record each candidate's saved `clipped_pixels` and `eligible_pixels` and include the baseline pair when its saved review already has that metric. Mark a missing baseline metric unavailable. Each eligible pixel with any channel above linear white contributes once before clamping and rounding. Use the existing saved review values. Record shadow noise, feather transitions, downstream response and whole-image benefit.
- [ ] Verify **Apply amount to saved area** retains a pending area draft in the trial copy and does not compound on earlier EV. Verify Reset retains the saved area. Existing coverage includes `test_saved_exposure_noncompounding_disable_compare_and_export` and `test_exposure_only_comparison_retains_cleanup_and_shading`.

### Task 4 — Verify evidence and recovery

- [ ] Reopen each preferred candidate and repeat the saved OFF comparison. Record before/after crops, the common revision identity, the effect settings and compare flag for each view, later-effect settings, outcome and any caveats. Review with the original author before photographic acceptance.
- [ ] On the authorized copies, export labelled drafts with complete native editable layers and a framed native companion. Verify aligned exposure/texture settings, support, protection, alpha and input RGB16. Confirm replay from pre-effect operands applies each saved pass once and reaches the selected foreground. Keep project and companion folders together. Existing coverage includes `test_texture_editable_replay_preserves_stage_order_and_alpha` and `test_texture_export_rejects_rehashed_untextured_pixels_on_native_and_companion_reuse`.

### Task 5 — Close or isolate a defect

- [ ] Close calibration with evidence and the human disposition for both controls when expected behavior holds. Skip product edits and new tests in that case.
- [ ] For a contract failure, capture the smallest reproducible saved and pending state, exact command or UI sequence and expected versus actual values. Isolate it in the relevant existing kernel, project, viewer or delivery test module. Confirm the regression fails on baseline, fix only the owning behavior, then rerun that regression and Task 1. Repeat the affected native comparison if pixel behavior changed. Keep preference-only findings in the calibration notes.
