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


def test_reviewed_photo_map_is_copy_only_hash_bound_and_retryable(tmp_path, monkeypatch):
    import hashlib
    import json

    from test_ingest import srgb_profile, tiff

    from blackmask import layout_migration
    from blackmask.layout_migration import stage_photo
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
    assert original.exists() and project.exists()
    assert (output / "source.json").stat().st_ino != (project / "source.json").stat().st_ino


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
