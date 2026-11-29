# Local texture and Local exposure validation design

**Date:** 28 November 2026, America/Toronto

**Source baseline:** `CoveMB/image-mask` main `5c278532938f7e851f7e38cfbdf4e99b8f9e88bc`

**Status:** Native validation and calibration proposal. Photographic review is pending.

## Intent and scope

Use **E1 Local texture** to bring out detail already captured in a selected area. Use **E2 Local exposure** to lift or shade one selected area by one signed EV amount. Both controls already ship. The initial work is to verify their existing behavior and establish a photographed example where each helps. A reproducible mismatch with the existing contract can justify a narrowly scoped correction after diagnosis.

The other workstreams own the expanded Stars Result treatment with separately authored Lift/Shade ovals and particle depth, and the standalone N2 Rim light. Those controls have their own comparisons and acceptance. This workstream adds zero settings, portable recipe sections, saved formats or adjustment slots. Portability and additional local adjustment slots would require separate scope.

## Approaches

Start with the existing controls on authorized native project copies. This measures the photographic value and user workflow without changing interfaces or stored data. A source-only audit establishes whether the functionality exists, but leaves the visual result and ergonomics unverified. Implementing another texture or exposure control would duplicate the shippable behavior. Reserve code changes for an observed contract failure with a smallest reproducible case.

## Existing controls

| Control | Settings and area | Independent comparison and retention |
| --- | --- | --- |
| **Local texture** | OFF by default. **Strength** 0–100% (0%), **Detail scale** 2–16 native px (4 px), **Grain guard** 0–2% linear luminance (0.05%), **Protect highlights** 0–100% (100%). Any fractional values within those ranges are accepted. Choose **Local texture area** and author feathered Apply or hard Protect brush/rectangle shapes. | **Apply / replace texture area** saves the area and settings. **Apply texture settings to saved area** reuses current saved geometry. **Compare Local texture OFF** is read-only and recomputes later stages. **Disable texture** keeps saved inputs. |
| **Local exposure** | OFF / 0 EV by default. **Exposure EV** ranges from −3 to +3 in 0.1 UI steps. Choose **Local exposure area** and author feathered Apply or hard Protect brush/rectangle shapes. Multiple Apply shapes share one signed EV. | **Apply / replace exposure area** replaces the single saved selection. **Apply amount to saved area** reuses it. **Compare exposure OFF** keeps alpha and earlier stages and recalculates downstream effects. **Reset exposure (OFF / 0 EV)** retains the saved area. |

Both work offline and preserve saved A16. Protection and zero support preserve incoming RGB16 at the relevant effect stage. Other enabled effects can still change the composed pixel. Use a complete working revision and an accepted base or explicit unaccepted-candidate comparison. A changed matte can make an enabled effect stale. Reapply its area or use Disable/Reset before accepting or exporting the adjusted result. Portable Appearance recipes currently carry Exposure EV as a scalar draft value. Texture has no portable Appearance recipe section. Both have ordinary project recipe and saved revision support, including native editable operands and framed native companions.

## Native evidence

Use one authorized flower and one authorized insect project locally. Use an authorized standalone project copy or copy the full managed bundle into the trial library, so its project sits at `Photos/<frozen photo name>/project` under that library's configured destination. Pass the trial library's explicit `--config FILE`. On the flower, prefer a captured focal ridge for texture and a single illuminated fold or shaded recess for exposure. On the insect, choose a captured thorax, wing or similar detail and protect vulnerable highlights and hairs. Use a source-backed selection where separation is visible in the Source. Compare identical native crops with guides hidden, then inspect the whole Result at the intended delivery size. Use the actual saved source, matte, alpha and effect stack throughout. Keep private captures and crops outside Git.

Keep the current accepted revision, keep other effects and their pending drafts, and record any downstream recomputation. Compare a retained baseline with at most two candidates per control in each bounded assisted cycle. Stop on ambiguity, visible regression or lack of improvement. Record native crop coordinates, revision/effect settings, diagnostics, benefit and failure cues, and human disposition. For exposure, use the saved `clipped_pixels` and `eligible_pixels` metrics on each candidate and on a baseline when present. Each eligible pixel with any channel above linear white is counted once before clamping and rounding. A subtle effect that adds no clear benefit can remain OFF. A user judges the photograph. Generated reference images illustrate intent and retain their **AI-GENERATED CONCEPT** marking. They supply neither native pixel evidence nor acceptance and never enter the effect pipeline.

[Local texture workflow](https://github.com/CoveMB/image-mask/blob/5c278532938f7e851f7e38cfbdf4e99b8f9e88bc/docs/workflow.md#local-texture) · [Local exposure workflow](https://github.com/CoveMB/image-mask/blob/5c278532938f7e851f7e38cfbdf4e99b8f9e88bc/docs/workflow.md#local-exposure) · [Texture file contract](https://github.com/CoveMB/image-mask/blob/5c278532938f7e851f7e38cfbdf4e99b8f9e88bc/docs/file-contract.md#optional-local-texture) · [Exposure file contract](https://github.com/CoveMB/image-mask/blob/5c278532938f7e851f7e38cfbdf4e99b8f9e88bc/docs/file-contract.md#optional-local-exposure)
