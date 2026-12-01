# Stars sizing and placement

A photographer can generate an irregular field of distant stars, see a few clearly larger glows in front of a masked subject, and add a star at a specific point in a centered or native Result.

## Photographic behavior

- A newly generated field mixes fine and medium sizes with occasional larger background points. Positions, sizes, brightness and rare rays vary by seed without a repeating ordinal pattern. Increasing Count preserves the existing prefix and increasingly adds fine dust.
- Choose a local 32-bit seed once when explicitly creating a new automatic field. Keep it with the draft through preview, Apply, failure and retry. Retain typed seeds, and advance **Next star pattern** with the existing unsigned wraparound. Opening, exporting or changing brightness keeps the field.
- At an ordinary count of 128 or 192 and default Depth zero, place a few separated foreground glows on a suitably sized unprotected subject. Aim initially for two to four, varying with support and seed. Use the actual matte and hard protection. Allow fewer on small or restricted subjects. An empty or fully protected subject receives none. Count zero disables the automatic field. Keep anchor selection independent of subject brightness, relief, Amount and viewport.
- A rear star is transmitted through partial alpha and hidden wherever the matte is opaque. A foreground light has a distinctive luminous core and soft halo, which may cross the silhouette. Every individual foreground profile is larger than the widest background profile, including manually placed background lights, rays and open-sky Near accents. Start calibration with a foreground minimum of 1.5 times the widest background diameter measured at 10% of isolated peak emission on the long axis. Confirm the impression at normal viewing size. Clipping, overlapping lights and saturated pixels affect apparent brightness.
- Near can strengthen the selected foreground glows and add bounded background accents. Far remains behind the subject. Base glows work at Depth zero. Hard-protected output keeps its precise RGB, including when covered by a halo or by a projected filter footprint.

## Local placement

**Add star here** arms a pointer or tap action on the current editable Result or the saved centered presentation. On open black space it suggests Background. On eligible subject pixels it suggests In front. Background is available behind the subject. An in-front point requires subject support. Distinguish placement padding within the photo from window letterboxing.

Confirm position and role in a draft marker and selectable list. Provide labelled numeric coordinates, a keyboard way to place and move a star, remove and cancel. Existing candidate opt-in, explicit Apply, stale-view and history gates still apply. Report hidden or blocked points. An existing foreground point whose centre loses support stays editable and is suppressed. An authored-only look can start with Count zero. A master-off or Amount-zero look retains all authored settings. The depth comparison keeps authored points.

A point belongs to the source's oriented coordinate plane. It can be centred in verified saved-placement padding. Store position, depth, stable identity, appearance version and sufficient verified placement evidence for an off-capture coordinate. Its appearance is independent of seed and subsequent patterns. On a move, validate the destination against the current working view and retain that geometry. Show the portion that intersects any native or framed view, including halo tails across the capture boundary.

## Saved work and delivery

Old v1/v2 revisions render with their saved generator. Adding a point to an older field preserves its existing automatic field. Existing historical glints retain their appearance. New foreground points respect the largest supported background profile on that photo. With all other settings held fixed, an authored edit affects only its old and new supports. Removing the last authored point restores the donor RGB exactly. Changing the automatic pattern keeps all authored points. Distinguish an explicit new pattern from an ordinary Apply.

Use existing controls and versioned photo-specific records. Keep source, matte, saved foreground, diagnostic and transparent outputs, relief, acceptance and recoverable history intact. Support native, saved placement, Add margins, Match series and editable replay. Use existing 65,536-byte ingress, 100-million-visit and 512 MiB added-memory limits. Limit authored points to 64 initially. No additional dependencies or models.

Use synthetic fixtures for engineering evidence. Human photographic acceptance remains a separate decision. The underlying sampling and reconstruction choices are informed by [JCGT's graphics hash evaluation](https://jcgt.org/published/0009/03/02/paper.pdf) and [PBRT's image reconstruction guidance](https://www.pbr-book.org/4ed/Sampling_and_Reconstruction/Image_Reconstruction).
