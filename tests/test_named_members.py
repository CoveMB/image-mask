from pathlib import Path

import pytest
from test_library import library_fixture

from blackmask import library
from blackmask.project import ProjectError


def test_new_photo_owns_named_initial_member_and_reuses_capture(tmp_path):
    _, config, source, _ = library_fixture(tmp_path)
    camera_bytes = source.read_bytes()
    member = library.import_photo(config, source, subject="sample", development={})
    assert member.parts[-2:] == ("projects", "original_edits")
    from blackmask.members import member_location, photo_registry

    photo = member.parent.parent
    assert member_location(member, config) == (photo, "projects", "original_edits")
    assert photo_registry(photo)["featured"] == {"kind": "projects", "name": "original_edits"}
    assert (photo / "original" / source.name).read_bytes() == camera_bytes
    duplicate = config.destination / "Inbox" / "another.tif"
    duplicate.write_bytes(camera_bytes)
    assert library.import_photo(config, duplicate, subject="again", development={}) == member
    assert duplicate.exists()
    with pytest.raises(ProjectError):
        library.validate_library_project(member, library.StorageConfig(tmp_path / "wrong"))


def test_named_location_refuses_stripped_source_and_foreign_copy(tmp_path):
    import json
    import shutil

    _, config, source, _ = library_fixture(tmp_path)
    member = library.import_photo(config, source, subject="sample", development={})
    copy = tmp_path / "misplaced"
    shutil.copytree(member, copy)
    with pytest.raises(ProjectError):
        library.validate_library_project(copy, config)
    record = json.loads((member / "source.json").read_bytes())
    for field in ("library", "original_filename", "member"):
        record.pop(field, None)
    record["schema_version"] = 2
    (member / "source.json").write_text(json.dumps(record))
    with pytest.raises(ProjectError):
        library.validate_library_project(member, config)


def _reviewed_photo_map(tmp_path):
    import hashlib
    import json

    from test_ingest import srgb_profile, tiff

    from blackmask.project import create_project

    source_root = tmp_path / "input"
    source_root.mkdir()
    original = tiff(source_root / "camera.tif", profile=srgb_profile())
    camera_sha = hashlib.sha256(original.read_bytes()).hexdigest()
    folder = "P" + camera_sha[:12] + "_undated_Sample"
    project = create_project(
        original,
        source_root / "legacy",
        {},
        imported_photo={
            "photo_id": "P" + camera_sha[:12],
            "folder_basename": folder,
            "original_filename": original.name,
            "sidecars": [],
        },
    )

    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    key = {"kind": "projects", "name": "original_edits"}
    proposal = {
        "schema_version": 1,
        "kind": "photo-layout-proposal",
        "folder_basename": folder,
        "capture_sha256": camera_sha,
        "original_filename": original.name,
        "sidecars": [],
        "primary": key,
        "members": [
            {
                "member": key,
                "source_record_sha256": sha(project / "source.json"),
                "state_sha256": sha(project / "state.json"),
                "working": None,
                "accepted": None,
                "latest": None,
                "base": None,
            }
        ],
        "files": [{"from": original.name, "to": "original/" + original.name, "sha256": camera_sha}]
        + [
            {
                "from": str(p.relative_to(source_root)),
                "to": str(Path("projects/original_edits") / p.relative_to(project)),
                "sha256": sha(p),
            }
            for p in project.rglob("*")
            if p.is_file()
        ],
    }
    spec = tmp_path / "map.json"
    spec.write_text(json.dumps(proposal))
    config = library.StorageConfig(tmp_path / "rehearsal")
    return config, source_root, original, project, spec, proposal


def test_reviewed_photo_map_is_copy_only_hash_bound_and_retryable(tmp_path, monkeypatch):
    import json

    from blackmask import layout_migration
    from blackmask.layout_migration import stage_photo
    from blackmask.project import digest

    config, source_root, original, project, spec, proposal = _reviewed_photo_map(tmp_path)
    folder = proposal["folder_basename"]
    proposal["directories"] = ["projects/original_edits/auxiliary/empty"]
    spec.write_text(json.dumps(proposal))

    def sha(path):
        return digest(path.read_bytes())

    assert stage_photo(config, source_root, spec, sha(spec), dry_run=True)["input_hashes_verified"]
    assert not config.destination.exists()
    with pytest.raises(ProjectError, match="digest"):
        stage_photo(config, source_root, spec, "0" * 64)
    publish = layout_migration._exclusive_rename

    def interrupt_after_publish(source, target):
        publish(source, target)
        raise OSError("interrupted after publishing the whole photo")

    with monkeypatch.context() as fault:
        fault.setattr(layout_migration, "_exclusive_rename", interrupt_after_publish)
        with pytest.raises(OSError, match="interrupted after publishing"):
            stage_photo(config, source_root, spec, sha(spec))
    assert stage_photo(config, source_root, spec, sha(spec))["publication"] == "verified-existing"
    assert not list((config.destination / "Inbox").glob(".layout-*"))
    output = config.destination / "Photos" / folder / "projects/original_edits"
    assert (output.parents[1] / "layout-proposal.json").read_bytes() == spec.read_bytes()
    assert (output / "auxiliary/empty").is_dir()
    assert original.exists() and project.exists()
    assert (output / "source.json").stat().st_ino != (project / "source.json").stat().st_ino


def test_layout_stage_refuses_a_second_folder_for_one_capture(tmp_path):
    import json

    from blackmask.layout_migration import stage_photo
    from blackmask.project import digest

    config, inputs, _, _, spec, proposal = _reviewed_photo_map(tmp_path)
    stage_photo(config, inputs, spec, digest(spec.read_bytes()))
    original_folder = proposal["folder_basename"]
    proposal["folder_basename"] = original_folder + " renamed"
    spec.write_text(json.dumps(proposal))
    with pytest.raises(ProjectError, match="already has an owner"):
        stage_photo(config, inputs, spec, digest(spec.read_bytes()))
    assert [path.name for path in (config.destination / "Photos").iterdir()] == [original_folder]


@pytest.mark.parametrize("interruption", ["copied", "metadata", "assembled"])
def test_layout_stage_reuses_owned_files_when_resumed(tmp_path, monkeypatch, interruption):
    from blackmask import layout_migration, project
    from blackmask.project import digest

    config, inputs, original, _, spec, proposal = _reviewed_photo_map(tmp_path)
    expected = digest(spec.read_bytes())
    owner = layout_migration
    if interruption == "copied":
        copy = layout_migration._copy_files

        def pause(*args, **kwargs):
            copy(*args, **kwargs)
            raise OSError("interrupted after copying")

        method = "_copy_files"
    elif interruption == "metadata":
        publish = project._publish_new_file

        def pause(source, target):
            if target.name == "photo.json":
                raise OSError("interrupted before linking metadata")
            publish(source, target)

        owner = project
        method = "_publish_new_file"
    else:

        def pause(*args, **kwargs):
            raise OSError("interrupted before publishing")

        method = "_exclusive_rename"
    with monkeypatch.context() as fault:
        fault.setattr(owner, method, pause)
        with pytest.raises(OSError, match="interrupted"):
            layout_migration.stage_photo(config, inputs, spec, expected)
    inbox = config.destination / "Inbox"
    (stage,) = inbox.glob(".layout-*")
    relative = Path(proposal["folder_basename"], "original", original.name)
    retained_inode = (stage / "Photos" / relative).stat().st_ino

    def space_for_metadata_only(_path, required):
        if required > 1024**2:
            raise ProjectError("No space for another copy")

    monkeypatch.setattr(layout_migration, "check_space", space_for_metadata_only)
    assert (
        layout_migration.stage_photo(config, inputs, spec, expected)["publication"] == "published"
    )
    assert (config.destination / "Photos" / relative).stat().st_ino == retained_inode
    assert not list(inbox.glob(".layout-*"))


def test_layout_stage_rejects_a_retained_broken_revision_without_saved_pointers(tmp_path):
    import json

    from blackmask.layout_migration import stage_photo
    from blackmask.project import digest

    config, inputs, _, project, spec, proposal = _reviewed_photo_map(tmp_path)
    manifest = project / "revisions/rev-008/manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}")
    proposal["files"].append(
        {
            "from": manifest.relative_to(inputs).as_posix(),
            "to": "projects/original_edits/revisions/rev-008/manifest.json",
            "sha256": digest(manifest.read_bytes()),
        }
    )
    spec.write_text(json.dumps(proposal))
    with pytest.raises(ProjectError):
        stage_photo(config, inputs, spec, digest(spec.read_bytes()))
    assert not list((config.destination / "Photos").iterdir())


def test_layout_inspect_detects_a_file_missing_from_a_retained_revision_map(tmp_path):
    import json

    from blackmask.layout_migration import stage_photo
    from blackmask.project import digest

    config, inputs, _, project, spec, proposal = _reviewed_photo_map(tmp_path)
    manifest = project / "revisions/rev-008/manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}")
    (manifest.parent / "recipe.toml").write_text("# retained recipe")
    proposal["files"].append(
        {
            "from": manifest.relative_to(inputs).as_posix(),
            "to": "projects/original_edits/revisions/rev-008/manifest.json",
            "sha256": digest(manifest.read_bytes()),
        }
    )
    incomplete_copy = inputs / "supplemental" / "manifest.json"
    incomplete_copy.parent.mkdir()
    incomplete_copy.write_bytes(manifest.read_bytes())
    proposal["files"].append(
        {**proposal["files"][-1], "from": incomplete_copy.relative_to(inputs).as_posix()}
    )
    spec.write_text(json.dumps(proposal))
    with pytest.raises(ProjectError, match="missing from the proposal:.*recipe.toml"):
        stage_photo(config, inputs, spec, digest(spec.read_bytes()), dry_run=True)
    assert not config.destination.exists()


def test_layout_retry_preserves_unrecognized_data_in_the_retained_stage(tmp_path, monkeypatch):
    from blackmask import layout_migration
    from blackmask.project import digest

    config, inputs, _, _, spec, proposal = _reviewed_photo_map(tmp_path)
    expected = digest(spec.read_bytes())

    def pause(*args):
        raise OSError("interrupted before publishing")

    with monkeypatch.context() as fault:
        fault.setattr(layout_migration, "_exclusive_rename", pause)
        with pytest.raises(OSError, match="interrupted"):
            layout_migration.stage_photo(config, inputs, spec, expected)
    (stage,) = (config.destination / "Inbox").glob(".layout-*")
    foreign = stage / "Photos" / proposal["folder_basename"] / ".state-foreign.tmp"
    foreign.write_bytes(b"unknown data")
    with pytest.raises(ProjectError, match="Unexpected migration stage entry"):
        layout_migration.stage_photo(config, inputs, spec, expected)
    assert foreign.read_bytes() == b"unknown data"
    assert not list((config.destination / "Photos").iterdir())


def test_base_selection_keeps_working_member_and_forks_centered_placement(tmp_path, monkeypatch):
    import json

    from test_previews import generate, managed

    from blackmask import members, operations
    from blackmask.base_mask import ensure_base_previews, read_base_mask
    from blackmask.presentations import read_member_placement
    from blackmask.project import digest, read_project

    _, config, working = managed(tmp_path)
    revision = generate(working, config)["revision"]
    manifest = digest((working / "revisions" / revision / "manifest.json").read_bytes())
    before = (working / "state.json").read_bytes()
    monkeypatch.chdir(tmp_path)
    base, pin = members.save_named_base(
        config, working.relative_to(tmp_path), "centered_mask", revision, manifest, centered=True
    )
    assert (
        members.save_named_base(
            config, working, "centered_mask", revision, manifest, centered=True
        )[0]
        == base
    )
    assert (
        read_project(working)["latest_result_revision"] == revision
        and (working / "state.json").read_bytes() == before
    )
    assert not (working / "collection-base-mask.json").exists()
    assert read_member_placement(base) is not None
    relative_base = base.relative_to(tmp_path)
    assert members.save_named_base(config, relative_base, "centered_mask", revision, manifest) == (
        base,
        pin,
    )
    preview = ensure_base_previews(base, pin)
    assert set(json.loads((preview / "pair.json").read_bytes())["files"]) == {
        "source.png",
        "selected-mask.png",
        "source-and-selected-mask.png",
    }
    with pytest.raises(ProjectError, match="revision"):
        members.fork_member(config, relative_base, "projects", "Bad hash", manifest_sha256="0" * 64)
    branch = members.fork_member(config, relative_base, "projects", "new look")
    assert read_member_placement(branch) == read_member_placement(base)
    assert read_project(branch)["accepted_revision"] is None
    operations.accept_revision(branch, revision, storage_config=config)
    members.set_featured(config, branch.relative_to(tmp_path))
    assert members.photo_registry(branch.parent.parent)["featured"] == {
        "kind": "projects",
        "name": "new look",
    }
    assert read_base_mask(base) == pin and (working / "state.json").read_bytes() == before
    with pytest.raises(ProjectError, match="already exists|collides"):
        members.fork_member(config, base, "projects", "NEW LOOK")


def test_member_publication_restarts_after_rename_before_registry(tmp_path, monkeypatch):
    from test_previews import generate, managed

    from blackmask import members
    from blackmask.project import digest

    _, config, source = managed(tmp_path)
    rev = generate(source, config)["revision"]
    raw = digest((source / "revisions" / rev / "manifest.json").read_bytes())
    photo = source.parents[1]
    owner = members.photo_registry(photo)
    original = members._atomic_json

    def interrupt(path, *args, **kw):
        if path == photo / members.REGISTRY:
            raise OSError("interrupted registry publication")
        return original(path, *args, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(members, "_atomic_json", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            members.fork_member(
                config, source, "projects", "side", revision=rev, manifest_sha256=raw
            )
    assert members.photo_registry(photo) == owner
    with pytest.raises(ProjectError):
        members.member_location(photo / "projects/side", config)
    assert members.resume_member(photo) == photo / "projects/side"
    assert members.member_location(photo / "projects/side", config) == (photo, "projects", "side")
    assert not (photo / members.PUBLICATION).exists()


def test_member_retry_revalidates_and_syncs_its_renamed_target(tmp_path, monkeypatch):
    from test_previews import generate, managed

    from blackmask import members
    from blackmask.project import digest

    _, config, source = managed(tmp_path)
    revision = generate(source, config)["revision"]
    manifest = source / "revisions" / revision / "manifest.json"
    photo = source.parents[1]
    target = photo / "projects" / "retry"
    journal = photo / members.PUBLICATION
    sync = members._sync_directory

    def fail_after_rename(path):
        if path == target.parent and target.exists():
            raise OSError("interrupted while syncing the member group")
        sync(path)

    with monkeypatch.context() as fault:
        fault.setattr(members, "_sync_directory", fail_after_rename)
        with pytest.raises(OSError, match="interrupted"):
            members.fork_member(
                config,
                source,
                "projects",
                target.name,
                revision=revision,
                manifest_sha256=digest(manifest.read_bytes()),
            )
    state = target / "state.json"
    expected = state.read_bytes()
    state.unlink()
    with pytest.raises(ProjectError, match="state.json"):
        members.resume_member(photo)
    assert journal.exists()
    state.write_bytes(expected)
    paths = []

    def record_sync(path):
        paths.append(path)
        sync(path)

    monkeypatch.setattr(members, "_sync_directory", record_sync)
    assert members.resume_member(photo) == target
    assert target.parent in paths
    assert not journal.exists()


def test_member_publication_binds_the_raw_registry_bytes(tmp_path):
    import json

    from test_previews import generate, managed

    from blackmask import members
    from blackmask.project import digest

    _, config, source = managed(tmp_path)
    revision = generate(source, config)["revision"]
    manifest = source / "revisions" / revision / "manifest.json"
    photo = source.parents[1]
    registry = photo / members.REGISTRY
    registry.write_text(json.dumps(json.loads(registry.read_bytes()), indent=2))
    result = members.fork_member(
        config,
        source,
        "projects",
        "pretty file",
        revision=revision,
        manifest_sha256=digest(manifest.read_bytes()),
    )
    assert members.member_location(result, config) == (photo, "projects", "pretty file")
    assert not (photo / members.PUBLICATION).exists()


def test_collection_capture_cannot_be_silently_registered_in_an_alternate_library(
    tmp_path, monkeypatch
):
    from dataclasses import replace

    from blackmask import collection_context

    _, config, source, _ = library_fixture(tmp_path)
    capture = source.read_bytes()
    member = library.import_photo(config, source, subject="sample", development={})
    monkeypatch.setattr(
        collection_context, "workspace_binding", lambda: (tmp_path / "workspace", config)
    )
    alt = library.StorageConfig(tmp_path / "other")
    library.ensure_library(alt)
    duplicate = alt.destination / "Inbox/copy.tif"
    duplicate.write_bytes(capture)
    with pytest.raises(ProjectError, match="bound Library"):
        library.import_photo(alt, duplicate, subject="try", development={})
    assert duplicate.exists() and not list((alt.destination / "Photos").iterdir())
    experiment = replace(alt, experiment=True)
    other = library.import_photo(experiment, duplicate, subject="test", development={})
    assert other != member
    with pytest.raises(ProjectError, match="bound Library"):
        library.validate_library_project(other, alt)


def test_bound_capture_reservation_blocks_alternate_import_and_resume(tmp_path, monkeypatch):
    from dataclasses import replace

    from blackmask import collection_context

    _, bound, capture, _ = library_fixture(tmp_path)
    alternate = library.StorageConfig(tmp_path / "other")
    library.ensure_library(alternate)
    duplicate = alternate.destination / "Inbox" / "copy.tif"
    duplicate.write_bytes(capture.read_bytes())
    monkeypatch.setattr(
        collection_context, "workspace_binding", lambda: (tmp_path / "workspace", bound)
    )

    def pause(*args):
        raise OSError("import reserved")

    with monkeypatch.context() as fault:
        fault.setattr(library, "_resume_locked", pause)
        with pytest.raises(OSError, match="reserved"):
            library.import_photo(bound, capture, subject="primary", development={})
        with pytest.raises(ProjectError, match="bound Library"):
            library.import_photo(alternate, duplicate, subject="alternate", development={})
        with pytest.raises(OSError, match="reserved"):
            library.import_photo(
                replace(alternate, experiment=True), duplicate, subject="alternate", development={}
            )
    (pending,) = (alternate.destination / "Inbox/.imports").glob("P*/import.json")
    with pytest.raises(ProjectError, match="bound Library"):
        library.resume_import(alternate, pending)
    assert duplicate.exists() and not list((alternate.destination / "Photos").iterdir())
    assert library.resume_import(replace(alternate, experiment=True), pending).is_dir()


def test_member_resume_requires_experiment_when_bound_library_owns_the_photo(tmp_path, monkeypatch):
    from argparse import Namespace
    from dataclasses import replace

    from test_previews import generate, managed

    from blackmask import collection_context, member_cli, members
    from blackmask.project import digest

    _, alternate, project = managed(tmp_path)
    photo = project.parents[1]
    revision = generate(project, alternate)["revision"]
    raw = digest((project / "revisions" / revision / "manifest.json").read_bytes())
    original_write = members._atomic_json

    def pause(path, *args, **kwargs):
        if path == photo / members.REGISTRY:
            raise OSError("paused before registry commit")
        return original_write(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(members, "_atomic_json", pause)
        with pytest.raises(OSError, match="paused"):
            members.fork_member(
                alternate, project, "projects", "side", revision=revision, manifest_sha256=raw
            )
    prior = (photo / members.REGISTRY).read_bytes()
    bound = library.StorageConfig(tmp_path / "bound")
    library.ensure_library(bound)
    source = bound.destination / "Inbox" / "copy.tif"
    source.write_bytes((photo / "original" / "CAMERA.tif").read_bytes())
    library.import_photo(bound, source, subject="bound", development={})
    monkeypatch.setattr(
        collection_context, "workspace_binding", lambda: (tmp_path / "workspace", bound)
    )
    request = Namespace(command="member-resume", photo=photo)
    with pytest.raises(ProjectError, match="bound Library"):
        member_cli.run(request, alternate)
    assert (photo / members.REGISTRY).read_bytes() == prior
    assert (photo / members.PUBLICATION).exists()
    assert member_cli.run(request, replace(alternate, experiment=True))["project"] == str(
        photo / "projects/side"
    )


def test_import_resumes_before_advancing_when_the_named_member_group_sync_fails(
    tmp_path, monkeypatch
):
    _, config, source, _ = library_fixture(tmp_path)
    sync = library._sync_directory

    def fail_project_group(path):
        if path.name == "projects" and (path / "original_edits").is_dir():
            raise OSError("project group sync failed")
        sync(path)

    with monkeypatch.context() as fault:
        fault.setattr(library, "_sync_directory", fail_project_group)
        with pytest.raises(OSError, match="sync failed"):
            library.import_photo(config, source, subject="review", development={})
    (pending,) = (config.destination / "Inbox/.imports").glob("P*/import.json")
    assert library._read_import(pending.parent)["phase"] == "preparing"
    assert source.is_file()
    assert library.resume_import(config, pending).is_dir()


def test_base_preview_rejects_an_invalid_files_receipt(tmp_path):
    import json

    from test_previews import generate, managed

    from blackmask import members
    from blackmask.base_mask import ensure_base_previews
    from blackmask.project import digest

    _, config, original = managed(tmp_path)
    revision = generate(original, config)["revision"]
    raw = digest((original / "revisions" / revision / "manifest.json").read_bytes())
    base, pin = members.save_named_base(config, original, "base", revision, raw)
    preview = ensure_base_previews(base, pin)
    receipt = preview / "pair.json"
    data = json.loads(receipt.read_bytes())
    data["files"] = None
    receipt.write_text(json.dumps(data))
    original = receipt.read_bytes()
    with pytest.raises(ProjectError, match="preview"):
        ensure_base_previews(base, pin)
    assert receipt.read_bytes() == original


@pytest.mark.parametrize("separate_scratch", [False, True])
def test_base_preview_cleans_only_its_own_failed_write(tmp_path, monkeypatch, separate_scratch):
    from PIL import Image
    from test_previews import generate, managed

    from blackmask import base_mask, members
    from blackmask.project import digest

    _, config, original = managed(tmp_path)
    revision = generate(original, config)["revision"]
    raw = digest((original / "revisions" / revision / "manifest.json").read_bytes())
    # Build the base without its derived previews, then exercise their real publication.
    ensure = base_mask.ensure_base_previews
    with monkeypatch.context() as fault:
        fault.setattr(base_mask, "ensure_base_previews", lambda project, _pin: project / "previews")
        base, pin = members.save_named_base(config, original, "base", revision, raw)
    views = base / "previews"
    scratch = tmp_path / "scratch" if separate_scratch else views
    scratch.mkdir(parents=True, exist_ok=True)
    existing = scratch / ".pair-existing"
    existing.mkdir(parents=True, exist_ok=True)
    old_save = Image.Image.save

    def fail_third(image, stream, **kwargs):
        if str(stream.name).endswith("source-and-selected-mask.png"):
            assert Path(stream.name).parent.parent == scratch
            raise OSError("preview write failed")
        return old_save(image, stream, **kwargs)

    options = {"temporary_parent": scratch} if separate_scratch else {}
    with monkeypatch.context() as fault:
        fault.setattr(Image.Image, "save", fail_third)
        with pytest.raises(OSError, match="preview write failed"):
            ensure(base, pin, **options)
    assert set(scratch.iterdir()) == {existing}
    assert ensure(base, pin, **options).parent == views


def test_member_switch_allows_one_authorized_document_and_keeps_api_origin_scoped(tmp_path):
    from urllib.parse import urlsplit

    from test_previews import generate, managed
    from test_viewer import http

    from blackmask import members
    from blackmask.project import digest
    from blackmask.viewer import ReviewServer

    _, config, first = managed(tmp_path)
    revision = generate(first, config)["revision"]
    raw = digest((first / "revisions" / revision / "manifest.json").read_bytes())
    second = members.fork_member(
        config, first, "projects", "second", revision=revision, manifest_sha256=raw
    )
    with ReviewServer(first, storage_config=config) as root:
        url = urlsplit(root.open_member({"kind": "projects", "name": second.name}))
        window = root.member_windows[second]
        assert url.fragment == window.token and window.token != root.token
        nav = {
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document",
        }
        assert http(window, url.path)[0] == 403
        assert http(window, url.path, **dict(nav, Origin="http://unrelated.invalid"))[0] == 403
        assert http(window, "/api/state", **nav)[0] == 403
        assert http(window, url.path, **nav)[0] == 200
        assert http(window, url.path, **nav)[0] == 403
        assert http(window, "/api/state", **{"X-Blackmask-Token": root.token})[0] == 403
        assert http(window, "/api/state")[0] == 200


def test_layout_audit_finds_unregistered_project_and_orphan_final(tmp_path):
    from test_previews import managed

    from blackmask.member_cli import audit_layout

    _, config, member = managed(tmp_path)
    for relative in ("requests/matte-example/inputs", "recovery/restore-example"):
        snapshot = member / relative
        snapshot.mkdir(parents=True)
        for name in ("source.json", "state.json"):
            (snapshot / name).write_bytes((member / name).read_bytes())
    assert audit_layout(config, [])["status"] == "clean"
    nested = member / "trial"
    nested.mkdir()
    (nested / "source.json").write_bytes((member / "source.json").read_bytes())
    (nested / "state.json").write_bytes((member / "state.json").read_bytes())
    view = (
        config.destination
        / "Results Preview"
        / member.parents[1].name
        / "projects"
        / member.name
        / "rev-099.png"
    )
    view.parent.mkdir(parents=True)
    view.write_bytes(b"unregistered")
    assert {row["reason"] for row in audit_layout(config, [])["findings"]} == {
        "nested_unregistered_project",
        "unregistered_final_preview",
    }


def test_layout_audit_keeps_going_after_an_unreadable_final_receipt(tmp_path):
    from test_previews import managed

    from blackmask.member_cli import audit_layout

    _, config, member = managed(tmp_path)
    receipt = member / "finals/rev-010.json"
    receipt.parent.mkdir()
    receipt.write_text("{incomplete")
    unregistered = member.parent / "unregistered"
    unregistered.mkdir()
    report = audit_layout(config, [])
    assert {(row["reason"], row["path"]) for row in report["findings"]} == {
        ("invalid_final_registration", str(receipt)),
        ("unregistered_member", str(unregistered)),
    }


def test_layout_audit_only_scans_implicit_local_when_it_exists(tmp_path, monkeypatch):
    from test_previews import managed

    from blackmask import collection_context
    from blackmask.member_cli import audit_layout

    _, config, _ = managed(tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(collection_context, "workspace_binding", lambda: (workspace, config))
    assert audit_layout(config, [])["status"] == "clean"
    with pytest.raises((ProjectError, OSError)):
        audit_layout(config, [workspace / "local"])
