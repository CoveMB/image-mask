# Local photo library

The Library owns each capture once. Each photo can have several reusable bases
and independently editable projects. A base can hold a selected mask and its placement.
Each project keeps its revisions, settings, accepted presentations and exports.

Copy `config/storage.example.toml` to the ignored `config/storage.local.toml` and
choose a destination in `[storage]`. Replace the example's `/path/to/photo-library`
with your selected durable library location before initialization. The config may
also live outside the checkout when passed explicitly with `--config FILE`. Relative paths
are resolved against the selected configuration file's parent, so the same explicit
file selects the same library from another working directory or code checkout.
Collection commands in the checkout use its `config/storage.local.toml` by default.
The installed application accepts an explicit config from any directory. Use the global
`--experiment` flag for an intentional standalone copy of a collection capture or
an isolated Library in the workspace. Changing the setting does not move photos or journals.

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
| Find a managed capture or import and open a new Inbox capture | `--config FILE open SOURCE --subject LABEL` |
| Read existing project status | `--config FILE status PROJECT` |
| Repair the latest Result gallery image | `--config FILE preview repair PROJECT` |
| Verify the chosen base mask | `--config FILE base-mask PROJECT` |
| Show bases, projects and the featured member | `members PHOTO` |
| Save the viewed mask in a named base | `base-save PROJECT NAME --revision REV --manifest-sha256 HASH` |
| Center the mask at native scale | Add `--center` when saving a new base |
| Fork a project from a verified base | `branch BASE NAME` |
| Fork from a particular complete revision | `branch MEMBER NAME --revision REV --manifest-sha256 HASH` |
| Finish an interrupted member publication | `member-resume PHOTO` |
| Select the photo's featured result | `feature MEMBER` |
| Repair that project's final PNG previews | `--config FILE preview finals-repair PROJECT` |
| Check the layout and optional old working folders | `library-audit [--scan OLD_FOLDER]` |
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
capture and declared sidecars. `photo.json` lists the editable members. A new
import starts in `projects/original_edits/`; use `import --project-name NAME`
to choose another name. A matching adoption starts in `bases/mask/`.
The featured member supplies `Results Preview/<photo>/current.jpg`, including its
Draft/Accepted footer. [Focused comparisons](file-contract.md#focused-comparisons)
are filed by photo and member.

```text
Photos/<photo>/original/
Photos/<photo>/photo.json
Photos/<photo>/bases/<base>/                  editable layers, selected mask, previews
Photos/<photo>/projects/<project>/            independently editable history
Photos/<photo>/projects/<project>/exports/    full-size TIFF, viewing PNG and delivery manifest
Photos/<photo>/projects/<project>/finals/     accepted presentation receipts
Results Preview/<photo>/current.jpg
Results Preview/<photo>/projects/<project>/<revision>[--<presentation>].png
```

Open **Library bases and projects** in the review window to switch between members,
save a base from the viewed revision, or start a project. A branch from a base uses
its verified effects-free start. Choose **Start project from the viewed revision**
when you explicitly want its appearance. A centered base keeps the native pixels,
mask and integer placement editable. An odd canvas dimension can differ by one pixel
to keep equal margins. **Preview saved placement** shows its output separately from
the native coordinates used to edit the mask.

To compare new Stars placement with a saved look, start a project from the
viewed revision. In the CLI, pin both the revision and its manifest SHA-256.
The new project starts unaccepted with the same saved effects and placement.
After **Apply Stars**, use **Preview saved placement** to compare the two
looks at the same geometry. In the working Result, **Open saved placement for
Stars** and **Add star here** let you place a Background point in the centered
padding. **Select star** uses the same registered view to adjust one visible
star's size and warmth. Each point keeps its oriented native position when the
presentation changes. An editable framed delivery includes a native companion
for replay.
[Stars workflow](workflow.md#stars)

Accepting a revision and exporting its ordinary native Result registers the final
in that project's Results folder. Use `export PROJECT --accept-presentation` or the
corresponding export checkbox to register an explicitly reviewed presentation.
That choice uses the member's saved placement when available. A supplied framing
or series setting takes precedence. Use `--presentation-name NAME` to keep another
named presentation of the same revision.
Different projects and named presentations can each keep a final. Draft exports
stay under their project. A gallery error leaves the native delivery available for repair.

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

The complete frozen name must fit as a single directory component. Legacy single-project
photos that still use the flat JPEG also need room for the `.jpg` suffix. Both checks
use byte lengths on the selected filesystem. See the [gallery contract](file-contract.md#current-result-gallery).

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
source schema 4 for named members. Earlier single-project two-source photos use schema 3.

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

Selection on a fresh working project creates `bases/mask/` and keeps the original
working project. New base views live together under the base's `previews/` folder
in a directory bound to the selection and placement. Migrated matching pairs keep their
existing names and hashes. A failed member publication has an exact
`member-resume PHOTO` recovery path when a publication journal exists.
Saving a complete Result on the featured member maintains its `current.jpg` and
`preview.json` receipt. If the app reports a pending preview, use
`status PROJECT` to diagnose it and `preview repair PROJECT` to rebuild it.
If the selected base is in question, `base-mask PROJECT` checks its saved layers.

Show one full-frame Source and selected mask result side by side at the same
scale. Link their individual views and the gallery. Label an effects-free mask
view accordingly. If the gallery and selected base differ, name both revisions.
Use the [focused comparison workflow](file-contract.md#focused-comparisons) for
explicitly saved comparisons. Keep any supplemental two-panel chat view with
private review evidence.

## Rehearsing a collection migration

Use a separate destination and a file map reviewed against its SHA-256.
`--experiment --config REHEARSAL layout-inspect MAP --inputs INPUTS --sha256 HASH`
checks the files and paths without creating a photo. Replacing `layout-inspect` with
`layout-stage` verifies the copied files and publishes one complete photo to that
separate Library. A retry verifies the published photo or reuses verified files
in the matching private stage and copies any missing files. Each retained revision
must declare its files in the map and pass native validation before publication.
Changed or unrecognized files in a retained stage are held for inspection. The
photo keeps the exact file map, including the historical source locations of its
migrated bases and projects.
Keep the working collection, verification
copies and any live cutover or deletion decisions separate. A rehearsal copy on the
same physical drive shares its failure domain.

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
