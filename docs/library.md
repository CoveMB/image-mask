# Local photo library

The optional library owns each imported original once, alongside its editable
schema-2 project. Standalone projects remain supported. Processing stays local;
model setup is separate and never runs during library initialization or import.

Copy `config/storage.example.toml` to the ignored `config/storage.local.toml` and
choose a destination in `[storage]`. Replace the example's `/path/to/photo-library`
with your selected durable library location before initialization. The config may
also live outside the checkout when passed explicitly with `--config FILE`. Relative paths
are resolved against the selected configuration file's parent, so the same explicit
file selects the same library from another working directory or code checkout.
There is no automatic config search or fallback destination. Changing the setting
does not move an existing library or its pending imports.

The application environment, library and installed pinned model directories are
independent locations. No existing repository `local/` directory is required;
existing explicitly selected destinations there remain supported. Optional personal
references and developer/browser evidence are separate from the library.

Use the installed `blackmask` command, or `.venv/bin/blackmask` from the repository:

| Action | Command arguments |
| --- | --- |
| Create missing library folders | `--config FILE library-init` |
| Import one Inbox capture | `--config FILE import SOURCE --subject LABEL` |
| Include selected same-stem sidecars | Add one `--sidecar FILE` per file |
| Supply a known capture date | Add `--capture-date YYYY-MM-DD` |
| Resume an interrupted import | `--config FILE import-resume PENDING/import.json` |
| Adopt a saved project | `--config FILE adopt SOURCE --project STANDALONE --subject LABEL --capture-sha256 HASH --revision REV --manifest-sha256 HASH` |
| Retain a distinct approved working source | Add `--working-source FILE` to adoption |
| Open the returned project | `--config FILE open --project PROJECT` |
| Read existing project status | `--config FILE status PROJECT` |
| Repair the latest Result gallery image | `--config FILE preview repair PROJECT` |
| Verify the chosen base mask | `--config FILE base-mask PROJECT` |
| Save a focused comparison | `--config FILE review PROJECT --comparison --crops CROPS.json` |
| Inspect expendable processing predictions | `cache inspect PROJECT` |
| Clear the exact inspected eligible set | `--config FILE cache clear PROJECT --confirm DIGEST` |

Initialize first, then place the selected regular capture and optional sidecars
directly inside `Inbox`. No neighboring files are selected automatically. Sidecars
are preserved as provenance; their third-party edits are not applied. Existing
[source format, profile and development rules](../README.md#setup-and-quick-start)
apply, including explicit `--assume-srgb` or `--white-balance daylight` when needed.
Source-development review is optional; import does not accept a final photograph.

Cache inspection reports eligible logical bytes, protected entries and blockers.
Review its result before using its exact confirmation digest. Clearing affects only
verified single-link tile predictions; it preserves originals, models, editable
assets, exports and recovery history. A changed project or cache requires another
inspection. A partial-clear result reports the files actually removed and exits
nonzero. See the [cache contract](file-contract.md#inspecting-and-clearing-processing-cache)
for completion, preservation and durability limits.

The library contains `Inbox`, `Photos`, `Results Preview` and `Comparisons`.
An imported folder is named `P<12-source-hash-characters>_<date-or-undated>_<subject>`.
Use one readable subject component, with no surrounding whitespace, path separators
or control characters. Unicode and internal spaces are supported. The folder name
is frozen at import; the camera filename stays unchanged. Its `original/` holds the
capture and declared sidecars; `project/` holds the editable project. Import creates
no Result, gallery image or acceptance event. Explicit [focused comparisons](file-contract.md#focused-comparisons)
use `Comparisons/<photo_id>/`; this folder remains empty until requested.
Complete native generation maintains one `<frozen-folder-name>.jpg` with a
Draft/Accepted footer outside the photograph. It follows the latest generated Result
after restoring older work. This reduced lossy viewing copy never replaces editable
layers or native exports.

Explicit export defaults to a full native-size Result RGB16 TIFF and same-size
PNG8, with recipe, manifest and notes. Optional black/transparent views and the
editable layers are separate choices. Native editable layers stay in the native
folder; presentation exports can include a native editable companion. Export neither advances the
gallery nor saves presentation presets; see the
[delivery contract](file-contract.md#requested-result-deliveries).

Use the same explicit config for imported-project run, resume, acceptance, restore,
export and viewer actions. Read-only status/open without config reports missing
context. Configured reopen or explicit repair rebuilds pending output from saved
assets without models or the original. Polling never repairs. Native completion
survives gallery failure with `preview_pending`; resolve the reported cause and
retry repair. Unknown collisions and failed temporaries remain preserved.

New subject proposals must leave room for `.jpg` in the actual gallery parent's
filename-byte limit, including the fixed photo/date prefix. Unicode bytes count.
This check precedes duplicate lookup. Existing longer names and pending imports
remain usable: generation reports `name_too_long` with required/available bytes,
repair remains pending and acceptance changes are blocked. No alias or migration
is available. See the [gallery contract](file-contract.md#current-result-gallery).

Complete source hashes determine ownership. Reimporting identical bytes under a
different name, subject or development selection returns the existing project;
the extra Inbox capture and sidecars remain untouched. The JSON response reports
`input_preserved`. A matching interrupted import returns `status: "pending"` and
its exact recovery path. Resume that record explicitly rather than starting another
photo. A short-ID collision or malformed ownership record stops visibly.

Imports share one nonblocking library lock. A competing importer receives a busy
error and can retry; processing an existing photo uses its separate project lock.
Paths containing managed symlinks, dangling links, files in directory positions or
permission conflicts are rejected. New library/import directories are private
(0700), and new generated import/project files use 0600 even with a restrictive
umask. Existing permissions and moved original/sidecar modes are preserved.
Loading settings and reading status
create nothing. Selected paths must be valid before an import creates folders or
a lock file. Cross-device moves are refused before the first original moves; there
is no automatic copy/delete fallback.

The private `Inbox/.imports/` records the exact hashes and relative locations needed
after interruption. Preparation validates a complete developed project before any
original move. Resume checks actual Inbox, staging and final locations; it refuses
contradictory or changed files. Failed preparation attempts and uncertain remnants
remain preserved. Do not delete these records, move their contents by hand or
remove a lock file to recover. A failure after publication may leave a complete
photo with uncertain directory durability; resume checks and reports actual saved
state rather than promising rollback. Retain the original configuration to resume
an old library. See the normative [file contract](file-contract.md#configured-library-and-original-ownership).

## Adopting a saved project

Use `adopt` when a standalone project already contains the desired editable work.
Keep an independent recovery copy and place the exact capture and any explicitly
selected same-stem sidecars directly in `Inbox`. Supply the full capture hash and
the SHA-256 of the selected revision's `manifest.json`. If the saved working source
differs from the camera capture, also supply the exact approved development input
with `--working-source FILE`. The camera file owns the Library photo ID. The
working file must have the recorded hash and reproduce the oriented RGB16 pixels
and developed ID. Keep both files in backups and use an app version that supports
source schema 3 when the library contains any two-source photo.

Adoption validates a private copy of the standalone project and moves only the
declared Inbox files. It preserves the master, guides, edit history and working,
accepted and latest pointers. The previous source record stays in
`standalone-source.json`. Requests and reviews bound to the previous record keep
their bytes as history. Check configured status for stale operations and prepare
new requests or reviews against the managed project when needed.

If adoption gives an `import.json` recovery path, run `import-resume` on that
record. A stopped copy before reservation remains under `Inbox/.adopt-*` for
inspection. Keep it until the verified library and backup are available.

## Delivering a managed mask

Open the collection photo's managed project with the same explicit Library config.
For a newly imported photo with a chosen complete mask, use `base-mask PROJECT --select REV
--manifest-sha256 HASH`. A deliberate replacement also takes
`--expected-record-sha256` from the current verified record. If you have a separate
effects-free starting revision, use `--effects-free-revision REV` with selection
or adoption. It must preserve the selected mask and foreground. Use that verified
starting revision for separate appearance work. A later accepted appearance or
gallery update leaves the base selection intact.

Saving a complete Result maintains `Results Preview/<frozen-folder>.jpg` and the
project's `preview.json` receipt. If the app reports a pending preview, use
`status PROJECT` to diagnose it and `preview repair PROJECT` to rebuild it.
If the selected base is in question, `base-mask PROJECT` checks its saved layers.

Show one full-frame Source and selected mask result side by side at the same
scale. Link their individual views and the gallery. Label an effects-free mask
view accordingly. If the gallery and selected base differ, name both revisions.
Use the [focused comparison workflow](file-contract.md#focused-comparisons) for
explicitly saved comparisons. Keep any supplemental two-panel chat view with
private review evidence.

## Local models and backups

Optional `[models] sam_cache` and `vitmatte_cache` select existing pinned native
directories shared by all photos. Explicit CLI flags take precedence; config
precedes `BLACKMASK_SAM_CACHE` and `BLACKMASK_VITMATTE_CACHE`. `open` uses separate
SAM and ViTMatte Base paths. `run` selects SAM for preparation and Base for matte
or repair. `resume` uses Base. Switch an existing Small cache path after
[setting up and verifying Base](matting.md#explicit-model-setup), then reopen any
running review session to load the updated path. Missing or invalid pinned assets
remain errors. Initialization and import never copy or download models. Saved-layer
replay still needs no models or original path.

Keep the library and local config ignored or outside the repository. The root
`library/`, root `local/` and `config/storage.local.toml` are ignored by this
repository; another in-repository destination needs its own ignore rule before use.
Only the portable example is distributed. Ignored originals and recovery records
are not disposable and are not backed up by Git. Back up the whole library,
configuration and necessary model versions independently. No automatic migration,
watcher, catalog or cleanup runs.
