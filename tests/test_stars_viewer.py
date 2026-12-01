"""Stars through the authenticated viewer, saved comparisons and pending form."""

import base64
import json
from unittest.mock import patch

import numpy as np
import pytest
import tifffile
from test_background_pattern_project import pattern_request, target_settings
from test_background_pattern_viewer import png_pixels
from test_cloud_viewer import _row
from test_effects import fixture_project
from test_exposure import exposure_request
from test_spatial_fade import spatial_request, spatial_settings
from test_stars_lifecycle import stars_request, viewer_action
from test_stars_project import settings
from test_viewer import http, running
from test_viewer_page import run_page

from blackmask import operations
from blackmask import project as project_store
from blackmask.export import render_saved_result_with_alpha
from blackmask.pixel_math import result_rgb8
from blackmask.stars import default_stars_settings


def test_snapshot_apply_receipt_and_reopen(tmp_path):
    project, _, base = fixture_project(tmp_path)
    config = settings(lift=True, shade=True)
    with running(project) as server:
        initial = server.snapshot()
        row = _row(initial, base["revision"])
        assert row.get("alpha_sha256") and "stars" in row and row["stars"] is None
        assert initial["stars_defaults"] == default_stars_settings()
        request = viewer_action(project, stars_request(project, config, candidate=False))
        assert http(server, "/api/action", "POST", request)[0] == 202
        with server.action_lock:
            assert not server.action["error"]
            receipt = server.action["result"]
        current = server.snapshot()
        assert receipt["inputs_digest"] == current["inputs_digest"]
        assert initial["authoring_digest"] == current["authoring_digest"]
        saved = _row(current, receipt["revision"])
        assert saved["alpha_sha256"] == row["alpha_sha256"] == saved["stars"]["alpha_sha256"]
        assert receipt["stars"] == saved["stars"] and receipt["stars"]["settings"] == config
        assert receipt["base_manifest_sha256"] == row["revision_manifest_sha256"]
        assert receipt["revision_manifest_sha256"] == saved["revision_manifest_sha256"]
        reused = server.execute(viewer_action(project, stars_request(project, config)))
        assert reused["reused"] and reused["revision"] == receipt["revision"]
        assert reused["inputs_digest"] == server.snapshot()["inputs_digest"]
        assert initial["authoring_digest"] == server.snapshot()["authoring_digest"]
        assert current["accepted_revision"] == base["revision"]
    with running(project) as reopened:
        assert _row(reopened.snapshot(), receipt["revision"]) == saved


def test_stars_point_suggestion_uses_bound_native_matte_and_placement(tmp_path):
    from test_member_presentations import write_placement

    project, _, base = fixture_project(tmp_path)
    with running(project) as server:
        initial = server.snapshot()
        row = _row(initial, base["revision"])
        request = {
            "developed_id": initial["developed_id"],
            "revision": row["revision"],
            "revision_manifest_sha256": row["revision_manifest_sha256"],
            "center_xy": [3.5, 1.5],
            "view": "native",
        }
        status, data, _ = http(server, "/api/stars-point", "POST", request)
        assert status == 200 and json.loads(data)["suggested_role"] == "foreground"
        request["center_xy"] = [0.5, 1.5]
        status, data, _ = http(server, "/api/stars-point", "POST", request)
        assert status == 200 and json.loads(data)["suggested_role"] == "background"
        request["center_xy"] = [-0.5, 1.5]
        assert http(server, "/api/stars-point", "POST", request)[0] == 409
        write_placement(
            project, row["revision"], initial["developed_id"], row["revision_manifest_sha256"]
        )
        request["view"] = server.snapshot()["stars_placement"]["sha256"]
        status, data, _ = http(server, "/api/stars-point", "POST", request)
        assert status == 200 and json.loads(data)["padding"]
        write_placement(
            project,
            row["revision"],
            initial["developed_id"],
            row["revision_manifest_sha256"],
            translation_xy=(1, 1),
        )
        assert http(server, "/api/stars-point", "POST", request)[0] == 409
        assert server.snapshot()["working_revision"] == row["revision"]


def selection_request(snapshot, centre, *, view="native", bounds=None, scale=(1, 1), offset=0):
    row = _row(snapshot, snapshot["working_revision"])
    return {
        "developed_id": snapshot["developed_id"],
        "revision": row["revision"],
        "revision_manifest_sha256": row["revision_manifest_sha256"],
        "inputs_digest": snapshot["inputs_digest"],
        "view": view,
        "center_xy": list(centre),
        "visible_xyxy": bounds or [0, 0, *snapshot["dimensions_wh"]],
        "screen_scale_xy": list(scale),
        "offset": offset,
    }


def test_star_selection_pages_dense_visible_candidates_in_stable_order(tmp_path):
    from test_stars_lifecycle import stars_edit

    from blackmask.stars import star_points
    from blackmask.stars_store import saved_stars

    project, _, base = fixture_project(tmp_path)
    applied = operations.apply_operation(
        project, stars_edit(project, dict(settings(seed=157), star_count=8192), [], pattern="new")
    )
    revision, developed = applied["revision"], base["developed_id"]
    manifest = project_store.read_revision(project, revision, developed)
    operands = saved_stars(project, project / "revisions" / revision, manifest)
    first = next(star_points(operands))
    assert first.glow
    route = "/api/stars-point/select"
    with running(project) as server:
        initial = server.snapshot()
        query = selection_request(initial, (first.x, first.y), scale=(2, 2))
        status, body, _ = http(server, route, "POST", query)
        assert status == 200, body
        page = json.loads(body)
        assert page["candidates"][0]["target"] == first.target.record()
        assert len(page["candidates"]) == 12 and page["next_offset"] == 12
        status, body, _ = http(server, route, "POST", dict(query, offset=page["next_offset"]))
        assert status == 200
        following = json.loads(body)
        all_candidates = page["candidates"] + following["candidates"]
        identities = [json.dumps(point["target"], sort_keys=True) for point in all_candidates]
        assert len(identities) == len(set(identities))
        for point in all_candidates:
            x, y = map(int, point["center_xy"])
            assert not operands.protection[y, x]
            if point["target"]["domain"] != "foreground":
                assert operands.alpha16[y, x] < 65535
        assert http(server, route, "POST", dict(query, visible_xyxy=[0, 0, 1, 1]))[0] == 409
        assert http(server, route, "POST", dict(query, inputs_digest="0" * 64))[0] == 409
        assert http(server, route, "POST", dict(query, screen_scale_xy=[1, True]))[0] == 400
        assert server.snapshot()["working_revision"] == revision


def test_star_selection_uses_registered_padding_and_admits_before_decode(tmp_path, monkeypatch):
    from test_member_presentations import write_placement
    from test_stars_lifecycle import appearance_edit, per_star

    from blackmask import stars

    project, _, base = fixture_project(tmp_path)
    origin = project / "revisions" / base["revision"] / "manifest.json"
    write_placement(
        project, base["revision"], base["developed_id"], project_store.digest(origin.read_bytes())
    )
    raw = json.loads((project / "member-placement.json").read_bytes())
    view = project_store.digest(project_store._json_bytes(raw))
    point = {"id": "padding", "role": "background", "center_xy": [-0.5, 0.5]}
    appearance = per_star({"domain": "authored", "id": "padding"}, 150, 100)
    changed = operations.apply_operation(
        project,
        appearance_edit(project, dict(settings(), star_count=0), [point], [appearance], view=view),
    )
    with running(project) as server:
        initial = server.snapshot()
        route = "/api/stars-point/select"
        query = selection_request(
            initial,
            point["center_xy"],
            view=view,
            bounds=[0, 0, *raw["output_dimensions_wh"]],
            scale=(12, 12),
        )
        status, body, _ = http(server, route, "POST", query)
        assert status == 200, body
        assert json.loads(body)["candidates"] == [
            dict(appearance, center_xy=point["center_xy"], role="background")
        ]
        miss = selection_request(initial, (4.5, 2.5), scale=(50, 50))
        status, body, _ = http(server, route, "POST", miss)
        assert status == 200 and not json.loads(body)["candidates"]
        with monkeypatch.context() as context:

            def forbidden(*args):
                pytest.fail(
                    "selection reached revision/raster validation beyond its admitted visits"
                )

            context.setattr(stars, "STARS_MAX_VISITS", 24)
            context.setattr(server, "_validated_revision", forbidden)
            status, body, _ = http(server, route, "POST", query)
        assert status == 409 and b"budget" in body
        assert server.snapshot()["working_revision"] == changed["revision"]


def test_star_selection_admits_cold_exposure_operand_decodes(tmp_path, monkeypatch):
    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, exposure_request(project))
    operations.apply_operation(project, exposure_request(project, enabled=False))
    operations.apply_operation(project, stars_request(project, dict(settings(), star_count=1)))
    with running(project) as server:
        initial = server.snapshot()
        revision = initial["working_revision"]
        assert not _row(initial, revision)["local_exposure"]["enabled"]
        source_file = project / "source.json"
        source = json.loads(source_file.read_bytes())
        # Test admission using large native metadata without allocating large test rasters.
        source["metadata"].update(width=8000, height=10000)
        source_file.write_bytes(project_store._json_bytes(source))
        query = selection_request(initial, (0.5, 0.5))

        def forbidden(*args):
            pytest.fail("selection reached revision validation before admitting exposure decodes")

        monkeypatch.setattr(server, "_validated_revision", forbidden)
        with pytest.raises(project_store.ProjectError, match="memory budget"):
            server.select_star_point(query)


def test_padding_edit_tracks_which_working_matte_fits_the_placement(tmp_path):
    from test_matte_operations import approve, run_matte
    from test_member_presentations import write_placement
    from test_operations import edits, request
    from test_stars_lifecycle import stars_edit

    from blackmask.presentations import read_member_placement, render_placed_result
    from blackmask.project import ProjectError, _json_bytes, digest

    project, _, base = fixture_project(tmp_path)
    revision, developed = base["revision"], base["developed_id"]
    origin = project / "revisions" / revision / "manifest.json"
    write_placement(
        project, revision, developed, digest(origin.read_bytes()), translation_xy=(-1, 1)
    )
    raw = json.loads((project / "member-placement.json").read_bytes())
    token = digest(_json_bytes(raw))
    placement = read_member_placement(project)
    render_placed_result(project, revision, placement)
    config = dict(settings(), star_count=0)
    original = {"id": "padding", "center_xy": [2.5, -0.5], "role": "background"}
    authored = operations.apply_operation(
        project, stars_edit(project, config, [original], view=token)
    )
    old_points = authored["stars"]["settings"]["authored"]
    guide = {"id": "empty", "role": "background", "shape": "rectangle", "xyxy": [0, 0, 1, 1]}
    prepared = operations.apply_operation(
        project, request(project, guide_edits_file=edits(project, [guide]))
    )
    approve(project, prepared)
    working = run_matte(project)
    assert working["stars"]["settings"]["authored"] == old_points
    with pytest.raises(ProjectError, match="Placement clips nonzero native alpha"):
        render_placed_result(project, working["revision"], placement)

    with running(project) as server:
        row = _row(server.snapshot(), working["revision"])
        lookup = {
            "developed_id": developed,
            "revision": row["revision"],
            "revision_manifest_sha256": row["revision_manifest_sha256"],
            "center_xy": [3.5, -0.5],
            "view": token,
        }
        status, body, _ = http(server, "/api/stars-point", "POST", lookup)
        assert status == 409 and b"Placement clips nonzero native alpha" in body

    moved = dict(original, center_xy=[3.5, -0.5])
    with pytest.raises(ProjectError, match="Placement clips nonzero native alpha"):
        operations.apply_operation(project, stars_edit(project, config, [moved], view=token))
    kept = operations.apply_operation(
        project, stars_edit(project, dict(config, amount=0.4), [original])
    )
    assert kept["stars"]["settings"]["authored"] == old_points


@pytest.mark.parametrize("series_mode", [False, True])
def test_presentation_preview_validates_master_pixels_once_per_request(tmp_path, series_mode):
    from test_framing import margins
    from test_series_framing import series_settings

    project, _, base = fixture_project(tmp_path)
    with running(project) as server:
        state = server.snapshot()
        row = _row(state, base["revision"])
        data = {
            "developed_id": state["developed_id"],
            "revision": row["revision"],
            "revision_manifest_sha256": row["revision_manifest_sha256"],
        }
        if series_mode:
            route = "/api/series-preview"
            data["settings"] = series_settings(output_width_px=17, output_height_px=19).to_dict()
        else:
            route = "/api/framing-preview"
            data["margins"] = margins()
        with patch.object(
            project_store, "_developed_identity", wraps=project_store._developed_identity
        ) as pixels:
            status, body, _ = http(server, route, "POST", data)
        assert status == 200, body
        assert pixels.call_count == 1


def test_stars_relief_depth_compare_modes(tmp_path):
    project, _, base = fixture_project(tmp_path, np.full((64, 96, 3), 24000, np.uint16))
    config = settings(lift=True)
    config.update(star_count=32, amount=1.0)
    config["depth"]["amount"] = 1
    config["relief"]["lift_oval"].update(center_xy=[4, 2], radii_xy=[3, 2])
    with running(project) as server:
        saved = server.execute(
            viewer_action(project, dict(stars_request(project, config), scope_xyxy=[0, 0, 96, 64]))
        )
        off = server.execute(
            viewer_action(
                project, dict(stars_request(project, disable=True), scope_xyxy=[0, 0, 96, 64])
            )
        )
        snapshot = server.snapshot()
        assert off["stars"]["settings"] == dict(config, enabled=False)
        path = f"/image/result/{saved['revision']}/1,0,96,64"
        seen = []
        for suffix, mode in (
            ("", "none"),
            ("/stars-off", "all"),
            ("/stars-relief-off", "relief"),
            ("/stars-depth-off", "depth"),
        ):
            status, data, _ = http(server, path + suffix)
            assert status == 200
            native, _ = render_saved_result_with_alpha(
                project, saved["revision"], base["developed_id"], stars_compare=mode
            )
            np.testing.assert_array_equal(png_pixels(data), result_rgb8(native)[:, 1:])
            seen.append(data)
        assert len(set(seen)) == 4
        for panel in ("black", "gray", "white", "alpha"):
            assert server.image(path.replace("/result/", f"/{panel}/")) == server.image(
                path.replace("/result/", f"/{panel}/").replace(saved["revision"], base["revision"])
            )
        assert server.snapshot() == snapshot


def test_pattern_and_spatial_previews_include_saved_stars(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, exposure_request(project, ev=0.75))
    with running(project) as server:
        stars = server.execute(viewer_action(project, stars_request(project, settings(lift=True))))
        fade = dict(spatial_settings(6, 4), preserve_highlights=1)
        current = operations.apply_operation(
            project, spatial_request(project, fade, candidate=True)
        )
        snapshot = server.snapshot()
        row = _row(snapshot, current["revision"])
        binding = {key: row[key] for key in ("revision", "revision_manifest_sha256")}
        binding.update(developed_id=snapshot["developed_id"], crop_xyxy=[0, 0, 6, 4])

        def preview(route, **fields):
            status, raw, _ = http(server, route, "POST", {**binding, **fields})
            assert status == 200, raw
            return png_pixels(base64.b64decode(json.loads(raw)["png_base64"]))

        off = preview("/api/spatial-preview", view="off", panel="result")
        before_fade, _ = render_saved_result_with_alpha(
            project, stars["revision"], snapshot["developed_id"]
        )
        np.testing.assert_array_equal(off, result_rgb8(before_fade))
        assert np.any(off != png_pixels(server.image(f"/image/result/{row['revision']}/0,0,6,4")))
        candidate = target_settings()
        proposed = preview(
            "/api/background-pattern-preview",
            inputs_digest=snapshot["inputs_digest"],
            background_pattern=candidate,
        )
        assert server.snapshot() == snapshot
        applied = operations.apply_operation(project, pattern_request(project, candidate))
        native, alpha = render_saved_result_with_alpha(
            project, applied["revision"], snapshot["developed_id"]
        )
        np.testing.assert_array_equal(proposed, result_rgb8(native, backdrop_only=alpha == 0))
        assert np.any(proposed[alpha == 0] != off[alpha == 0])


STARS_PAGE = r"""
const base = servedState.revisions[0], paths = [], originalFetch = fetch;
base.alpha_sha256='a'.repeat(64); base.hard_protection_sha256='b'.repeat(64);
globalThis.fetch=async(path,options)=>{
  if(path==='/api/action') servedState.action={name:'effects',running:true,error:null,result:null};
  paths.push(path);
  return originalFetch(path.replace(/\/stars(?:-depth|-relief)?-off$/, ''),options);
};
function edit(id,value) {
  if(typeof value==='boolean') $(id).checked=value; else $(id).value=String(value);
  $(id).oninput();
}
function advance(changes={}) {
  const old=servedState.revisions.at(-1), i=servedState.revisions.length+1;
  const row={...structuredClone(old), revision:'rev-'+String(i).padStart(3,'0'), revision_manifest_sha256:String(i).repeat(64), ...changes};
  servedState.revisions.push(row); servedState.working_revision=row.revision; return row;
}
async function view(row) { $('viewRevision').value=row.revision; await $('viewRevision').onchange(); }
async function complete(settings, changes={}) {
  const parent=servedState.revisions.at(-1);
  const row=advance({stars:{settings:structuredClone(settings),alpha_sha256:parent.alpha_sha256,protection_sha256:parent.hard_protection_sha256}});
  servedState.action={running:false,name:'effects',error:null,result:{parent:parent.revision,revision:row.revision,
    developed_id:servedState.developed_id, base_manifest_sha256:parent.revision_manifest_sha256,inputs_digest:servedState.inputs_digest,
    revision_manifest_sha256:row.revision_manifest_sha256, stars:structuredClone(row.stars), ...changes}};
  await refresh();return row;
}
"""


STARS_POINT_PAGE = (
    STARS_PAGE
    + r"""
let nextPoint = 0;
Object.defineProperty(globalThis, 'crypto', {value:{
  randomUUID(){return 'point-' + ++nextPoint;},
  getRandomValues(values){values[0]=24681012; return values;}
}});
const pointFetch = fetch;
globalThis.fetch = async(path, options) => path==='/api/stars-point'
 ? {ok:true,json:async()=>({suggested_role:'foreground',alpha:65535,protected:false,padding:false})}
 : pointFetch(path, options);
async function resultReady(){
  await ready();
  $('panel').value='result'; await $('panel').onchange();
}
async function keyboardPoint(x,y){
  await $('starsAddPoint').onclick();
  $('starsPointX').value=String(x); $('starsPointY').value=String(y);
  await $('starsSetPoint').onclick();
}
function holdStarsLookups(){
  const fallback=fetch, pending=[];
  globalThis.fetch=async(path, options)=>path==='/api/stars-point'
    ? new Promise((resolve,reject)=>pending.push({
        succeed:info=>resolve({ok:true,json:async()=>info}),
        fail:message=>reject(Error(message)),
      }))
    : fallback(path, options);
  return pending;
}
"""
)


STARS_PLACED_PAGE = (
    STARS_POINT_PAGE
    + r"""
servedState.stars_placement={sha256:'c'.repeat(64),output_dimensions_wh:[110,90],translation_xy:[5,5]};
const nativeFetch=fetch;
globalThis.fetch=async(path, options)=>{
  if(path.startsWith('/placed/')) return {ok:true,blob:async()=>new Blob(['synthetic placement'])};
  if(path==='/api/stars-point' && JSON.parse(options.body).center_xy[0]<0)
    return {ok:true,json:async()=>({suggested_role:'background',alpha:0,protected:false,padding:true})};
  return nativeFetch(path, options);
};
async function placedReady(){
  await resultReady();
  await $('starsPlaced').onclick();
  $('libraryPlacedImage').onload();
}
"""
)


def test_reloaded_stars_draft_reconciles_later_points_with_the_verified_receipt():
    run_page(
        STARS_POINT_PAGE
        + r"""
const stored = new Map();
globalThis.sessionStorage = {getItem:key=>stored.get(key)??null,
  setItem:(key,value)=>stored.set(key,value), removeItem:key=>stored.delete(key)};
await resultReady();
await keyboardPoint(33.25,21.5);
await $('starsApply').onclick();
const first = posts.at(-1).stars;
assert.equal(first.authored.length,1);
await keyboardPoint(40.25,19.5);
const both = structuredClone(starsDraft.points);
assert.equal(both.length,2);
starsDraft = starsSubmission = null;
actionWasRunning = false;
servedState.inputs_digest += '-published';
await complete({...first.settings, authored:first.authored.map(point=>({...point,profile_version:1}))});
assert.deepEqual(starsDraft.points,both);
assert.equal(starsDraft.base.base_revision,servedState.working_revision);
await view(servedState.revisions.at(-1));
assert.doesNotMatch($('starsDraftStatus').textContent,/Stale/);
$('starsCandidate').checked=true; $('starsCandidate').onchange();
assert.equal($('starsApply').disabled,false);
await $('starsApply').onclick();
assert.deepEqual(posts.at(-1).stars.authored,both);
"""
    )


def test_point_still_being_checked_when_apply_finishes_reports_retry():
    run_page(
        STARS_POINT_PAGE
        + r"""
await resultReady();
await keyboardPoint(33.25,21.5);
await $('starsApply').onclick();
const first=posts.at(-1).stars, pending=holdStarsLookups();
const adding=keyboardPoint(40.25,19.5);
while(!pending.length) await Promise.resolve();
await complete({...first.settings,authored:first.authored.map(point=>({...point,profile_version:1}))});
pending[0].succeed({suggested_role:'foreground',alpha:65535,protected:false,padding:false});
await adding;
assert.deepEqual(starsDraft.points,first.authored);
assert.match($('starsPointStatus').textContent,/place.*again/i);
"""
    )


@pytest.mark.parametrize("cancelled", [True, False])
def test_only_active_point_lookup_reports_errors(cancelled):
    run_page(
        STARS_POINT_PAGE
        + r"""
await resultReady();
const pending=holdStarsLookups(), adding=keyboardPoint(33.25,21.5);
while(!pending.length) await Promise.resolve();
if (CANCELLED) await $('starsCancelPoint').onclick();
pending[0].fail('synthetic lookup failure');
await adding;
assert.equal($('message').textContent,CANCELLED?'':'synthetic lookup failure');
assert.deepEqual(starsDraft.points,[]);
""".replace("CANCELLED", str(cancelled).lower())
    )


@pytest.mark.parametrize("count", [192, 256])
def test_first_point_preserves_explicit_count_entered_while_stars_are_off(count):
    run_page(
        STARS_POINT_PAGE
        + f"""
await resultReady();
edit('starsCount',{count});
assert.equal($('starsEnabled').checked,false);
await keyboardPoint(33.25,21.5);
await $('starsApply').onclick();
assert.equal(posts.at(-1).stars.settings.star_count,{count});
assert.equal(posts.at(-1).stars.settings.seed,24681012);
assert.equal(posts.at(-1).stars.pattern,'new');
"""
    )


@pytest.mark.parametrize("failed", [False, True])
def test_point_inspection_ignores_saved_placement_reply_after_switch_to_native(failed):
    run_page(
        STARS_PLACED_PAGE
        + r"""
await placedReady();
await keyboardPoint(-.5,3);
const pending=holdStarsLookups();
await $('starsPoints').onchange();
assert.equal(pending.length,1);
$('starsPointView').value='native';
await $('starsPointView').onchange();
if (FAILED) pending[0].fail('stale placement error');
else pending[0].succeed({padding:true,protected:false,alpha:0});
await new Promise(resolve=>setImmediate(resolve));
assert.match($('starsPointStatus').textContent,/Open saved placement to inspect/);
""".replace("FAILED", str(failed).lower())
    )


def test_removing_last_pending_padding_point_releases_its_placement_binding():
    run_page(
        STARS_PLACED_PAGE
        + r"""
await placedReady();
await keyboardPoint(-.5,3);
await keyboardPoint(-1.5,4);
await $('starsRemovePoint').onclick();
assert.equal(starsDraft.pointView,'c'.repeat(64));
$('starsPoints').value=starsDraft.points[0].id;
await $('starsPoints').onchange();
await $('starsRemovePoint').onclick();
edit('starsAmount',41);
servedState.stars_placement.sha256='d'.repeat(64);
await refresh();
assert.doesNotMatch($('starsDraftStatus').textContent,/Stale/);
await $('starsApply').onclick();
assert.equal(posts.at(-1).stars.view,'native');
assert.equal(posts.at(-1).stars.settings.amount,.41);
assert.deepEqual(posts.at(-1).stars.authored,[]);
"""
    )


def test_pointer_honors_explicit_background_on_opaque_subject():
    run_page(
        STARS_POINT_PAGE
        + r"""
await resultReady();
await $('starsAddPoint').onclick();
$('starsPointRole').value='background';
const [clientX,clientY]=nativeToScreen([30.5,20.5],canvas.getBoundingClientRect(),
  [canvas.width,canvas.height],transform,crop);
canvas.onpointerdown({clientX,clientY,button:0});
for(let i=0;i<20 && starsPointLookup;i++) await Promise.resolve();
assert.equal(starsDraft.points.length,1);
assert.equal(starsDraft.points[0].role,'background');
assert.match($('starsPointStatus').textContent,/opaque/);
"""
    )


def test_escape_cancels_placement_from_its_coordinate_controls():
    run_page(
        STARS_POINT_PAGE
        + r"""
await resultReady();
await $('starsAddPoint').onclick();
let prevented=false;
$('starsPointControls').onkeydown({key:'Escape',preventDefault(){prevented=true;}});
assert.equal(prevented,true);
assert.equal($('starsAddPoint').ariaPressed,'false');
assert.deepEqual(starsDraft.points,[]);
"""
    )


def test_new_automatic_seed_survives_failure_and_combines_with_authored_draft():
    run_page(
        STARS_PAGE
        + r"""
const draws = [];
Object.defineProperty(globalThis, 'crypto', {value:{
 getRandomValues(values){ draws.push(values.length); values[0]=24681012; return values; },
 randomUUID(){return '1'.repeat(32);}
}});
const starsFetch = fetch;
globalThis.fetch = async(path, options) => path==='/api/stars-point'
 ? {ok:true,json:async()=>({suggested_role:'foreground',alpha:16384,protected:false,padding:false})}
 : starsFetch(path, options);
await ready();
$('panel').value='result'; await $('panel').onchange();
await $('starsAddPoint').onclick();
assert.equal($('starsPointX').value,'');
$('starsPointX').value='33.25'; $('starsPointY').value='21.5';
await $('starsSetPoint').onclick();
assert.equal($('starsCount').value,'0');
assert.deepEqual(draws, []);
edit('starsCount',128);
assert.equal($('starsSeed').value,'24681012');
await $('starsApply').onclick();
const first = posts.at(-1).stars;
assert.equal(first.action,'edit');assert.equal(first.pattern,'new');
assert.equal(first.settings.seed,24681012);
assert.deepEqual(first.authored.map(({center_xy, role})=>({center_xy, role})), [
 {center_xy:[33.25,21.5],role:'foreground'}
]);
servedState.action={running:false,name:'effects',error:'synthetic test failure',result:null};
await refresh(); await $('starsApply').onclick();
assert.deepEqual(posts.at(-1).stars, first);
assert.deepEqual(draws,[1]);
"""
    )


def test_snapshot_apply_receipt_and_later_edits():
    run_page(
        STARS_PAGE
        + r"""
await ready();
assert.equal($('starsCount').value,'192');
edit('backgroundLightBrightness',32); const light=structuredClone(backgroundLightDraft);
edit('starsEnabled',true); edit('starsReliefEnabled',true);
assert.equal($('starsApply').disabled,true);
await $('starsAddOval').onclick(); edit('starsCenterX',27.25); edit('starsRotation',28.5);
$('starsRole').value='shade'; $('starsRole').onchange();
await $('starsAddOval').onclick(); edit('starsRadiusY',17.25);
edit('starsSeed',4294967295); await $('starsNextPattern').onclick();
edit('starsDepthAmount',35.25); edit('starsLiftEV',.4); edit('starsShadeEV',.15);
$('starsPlacement').value='near'; $('starsPlacement').onchange();
$('exposureEV').value='1.65';
await $('starsApply').onclick();
const sent=posts.at(-1).stars.settings; assert.equal(sent.seed,0);
assert.deepEqual(sent.depth,{amount:.3525,placement:'near'});
assert.equal(sent.relief.lift_oval.center_xy[0],27.25); assert.equal(sent.relief.lift_oval.rotation_degrees,28.5);
assert.equal(sent.relief.shade_oval.radii_xy[1],17.25);
assert.equal(sent.relief.lift_ev,.4); assert.equal(sent.relief.shade_ev,.15);
assert.equal($('starsAmount').disabled,false);
edit('starsAmount',72); edit('starsRadiusY',11.5);
const saved=await complete(sent);
assert.equal($('starsAmount').value,'72'); assert.equal($('starsRadiusY').value,'11.5');
assert.equal($('exposureEV').value,'1.65'); assert.deepEqual(light,backgroundLightDraft);
assert.match($('starsDraftStatus').textContent,/Unapplied/); assert.doesNotMatch($('starsDraftStatus').textContent,/Stale/);
assert.equal($('starsCandidate').checked,false);
await $('starsDisable').onclick(); assert.deepEqual(posts.at(-1).stars,{action:'disable'});
await complete({...sent,enabled:false});
assert.equal($('starsAmount').value,'72'); assert.equal($('starsRadiusY').value,'11.5');
await $('starsReload').onclick(); assert.equal($('starsAmount').value,'35'); assert.equal($('starsEnabled').checked,false);
$('starsRole').value='shade'; $('starsRole').onchange();assert.equal($('starsRadiusY').value,'17.25');
assert.equal($('exposureEV').value,'1.65');
"""
    )


@pytest.mark.parametrize(
    "changed", ["none", "alpha", "protection", "geometry", "source", "dimensions"]
)
def test_rebind_checks_alpha_and_saved_geometry(changed):
    run_page(
        STARS_PAGE
        + f"const changed={json.dumps(changed)};"
        + r"""
base.stars={settings:structuredClone(servedState.stars_defaults)};
await ready();edit('starsCount',23);
const row=advance();
if(changed==='alpha')row.alpha_sha256='x';
if(changed==='protection')row.hard_protection_sha256='y';
if(changed==='geometry')row.stars.settings.relief.lift_oval={type:'oval',center_xy:[4,5],radii_xy:[2,3],softness:.5,rotation_degrees:0};
if(changed==='source')servedState.developed_id='other';
if(changed==='dimensions')servedState.dimensions_wh=[99,100];
await refresh();await view(row);
assert.match($('starsDraftStatus').textContent,/Stale/); assert.equal($('starsApply').disabled,true);
assert.equal($('starsRebind').disabled,changed!=='none');
await $('starsRebind').onclick();
assert.equal($('starsCount').value,'23');
assert.equal(/Stale/.test($('starsDraftStatus').textContent),changed!=='none');
assert.equal(posts.length,0);
"""
    )


def test_history_cannot_apply():
    run_page(
        STARS_PAGE
        + r"""
base.stars={settings:{...structuredClone(servedState.stars_defaults),enabled:true}};
await ready();edit('starsCount',333);const row=advance();await refresh();await view(base);
assert.equal($('starsApply').disabled,true);await $('starsApply').onclick();await $('starsDisable').onclick();
assert.equal(posts.length,0);
for(const [id,suffix] of [['starsCompare','/stars-off'],['starsReliefCompare','/stars-relief-off'],['starsDepthCompare','/stars-depth-off']]){
 $(id).checked=true;await $(id).onchange();
 assert(paths.some(path=>path.startsWith('/image/result/'+base.revision+'/')&&path.endsWith(suffix)));
 assert.equal(['starsCompare','starsReliefCompare','starsDepthCompare'].filter(id=>$(id).checked).length,1);
 assert.equal($('starsCount').value,'333');assert.equal(posts.length,0);
}
"""
    )


def test_rejected_stars_dispatch_and_failed_receipt_keep_pending_draft():
    run_page(
        STARS_PAGE
        + r"""
await ready();edit('starsCount',17);
const normal=fetch; globalThis.fetch=async(path,options)=>path==='/api/action'?
  {ok:false,json:async()=>({error:'Rejected receipt'})}:normal(path,options);
await $('starsApply').onclick(); assert.equal($('starsApply').disabled,false);
assert.equal($('starsCount').value,'17');assert.match($('starsDraftStatus').textContent,/Unapplied/);
globalThis.fetch=normal;await $('starsApply').onclick();
servedState.action={name:'effects',running:false,error:'stale manifest',result:null};await refresh();
assert.equal($('starsApply').disabled,false);assert.equal($('starsCount').value,'17');
await $('starsApply').onclick();assert.equal(posts.at(-1).stars.settings.star_count,17);
"""
    )


def test_stars_oval_handles_and_keyboard_update_selected_role_only():
    run_page(
        STARS_PAGE
        + r"""
await ready();
const nativeEvent = p => {
  const [clientX,clientY]=nativeToScreen(p.map(axis=>axis+.5),canvas.getBoundingClientRect(),[canvas.width,canvas.height],transform,crop);
  return {clientX,clientY,pointerId:1};
};
function drag(a,b){canvas.onpointerdown(nativeEvent(a));canvas.onpointermove(nativeEvent(b));canvas.onpointerup(nativeEvent(b));}
const light=structuredClone(backgroundLightDraft);
await $('starsAddOval').onclick();edit('starsCenterX',30);edit('starsCenterY',35);
edit('starsRadiusX',12);edit('starsRadiusY',8);
drag([30,35],[32.5,39]); assert.equal($('starsCenterX').value,'32.5');
drag([44.5,39],[51.5,39]); assert.equal($('starsRadiusX').value,'19');
drag([32.5,47],[32.5,50]); assert.equal($('starsRadiusY').value,'11');
drag([63.5,39],[32.5,71]); assert.equal($('starsRotation').value,'90');
for (const [key,shiftKey] of [['ArrowLeft',false],['ArrowDown',true],[']',false]])
  canvas.onkeydown({key,shiftKey,preventDefault(){}});
assert.equal($('starsCenterX').value,'31.5');assert.equal($('starsRadiusY').value,'12');assert.equal($('starsRotation').value,'91');
$('starsRole').value='shade';$('starsRole').onchange(); assert.equal($('starsClearOval').disabled,true);
await $('starsAddOval').onclick();edit('starsCenterX',41);await $('starsClearOval').onclick();
assert.equal($('starsClearOval').disabled,true);
$('starsRole').value='lift';$('starsRole').onchange();assert.equal($('starsCenterX').value,'31.5');
assert.equal($('starsRotation').value,'91');assert.deepEqual(backgroundLightDraft,light);assert.equal(posts.length,0);
"""
    )


@pytest.mark.parametrize(
    "bad_receipt", ["stars", "parent", "base_manifest_sha256", "revision_manifest_sha256"]
)
def test_unverified_receipt_never_owns_a_pending_draft(bad_receipt):
    run_page(
        STARS_PAGE
        + f"const mismatch={json.dumps(bad_receipt)};"
        + r"""
await ready();edit('starsAmount',41);await $('starsApply').onclick();
const sent=posts.at(-1).stars.settings;edit('starsAmount',63);$('sharpeningDetail').value='2.25';
const current=await complete(sent,{[mismatch]:mismatch==='stars'?null:'not the submitted identity'});
assert.equal($('sharpeningDetail').value,'2.25');
assert.equal($('starsAmount').value,'63');assert.match($('starsDraftStatus').textContent,/Stale/);
assert.equal($('starsRebind').disabled,true);assert.equal($('starsApply').disabled,true);
globalThis.confirm=()=>false;await $('starsReload').onclick();assert.equal($('starsAmount').value,'63');
globalThis.confirm=()=>true;await $('starsReload').onclick();assert.equal($('starsAmount').value,'41');
"""
    )


def test_compare_excludes_pending_oval_overlay_and_canvas_gestures():
    run_page(
        STARS_PAGE
        + r"""
base.stars={settings:{...structuredClone(servedState.stars_defaults),enabled:true}};
await ready();await $('starsAddOval').onclick();edit('starsCenterX',38);
$('starsCompare').checked=true;await $('starsCompare').onchange();
const original=drawLightGeometry;let outlines=0;
drawLightGeometry=(...args)=>{outlines++;original(...args);};
draw();assert.equal(outlines,0);
canvas.onkeydown({key:'ArrowRight',preventDefault(){}});
assert.equal($('starsCenterX').value,'38');assert.equal(posts.length,0);
$('starsCompare').checked=false;await $('starsCompare').onchange();
assert(outlines>0);assert.equal($('starsCenterX').value,'38');
"""
    )


def test_pattern_total_preview_budget_includes_only_active_stars(tmp_path, monkeypatch):
    from blackmask import viewer

    project, _, _ = fixture_project(tmp_path)
    monkeypatch.setattr(viewer, "_PATTERN_PREVIEW_MAX_BYTES", 16 * 1024**2 + 12 * 1024)
    with running(project) as server:

        def request():
            snapshot = server.snapshot()
            row = _row(snapshot, snapshot["working_revision"])
            return {
                "revision": row["revision"],
                "revision_manifest_sha256": row["revision_manifest_sha256"],
                "inputs_digest": snapshot["inputs_digest"],
                "developed_id": snapshot["developed_id"],
                "crop_xyxy": [1, 0, 6, 4],
                "background_pattern": target_settings(),
            }

        def preview(data=None):
            return http(
                server,
                "/api/background-pattern-preview",
                "POST",
                request() if data is None else data,
            )

        assert preview()[0] == 200
        server.execute(
            viewer_action(project, stars_request(project, dict(settings(lift=True), star_count=0)))
        )
        bound_request = request()
        with (
            patch.object(server, "_image_png", wraps=server._image_png) as render,
            patch.object(
                tifffile.TiffPage, "asarray", autospec=True, side_effect=tifffile.TiffPage.asarray
            ) as decode,
        ):
            status, payload, _ = preview(bound_request)
            assert status == 400, payload
            assert "smaller crop" in json.loads(payload)["error"]
            render.assert_not_called()
            decode.assert_not_called()
        with monkeypatch.context() as room:
            room.setattr(viewer, "_PATTERN_PREVIEW_MAX_BYTES", 32 * 1024**2)
            assert preview()[0] == 200
        server.execute(viewer_action(project, stars_request(project, disable=True)))
        assert preview()[0] == 200


@pytest.mark.parametrize("reused", [False, True])
@pytest.mark.parametrize("changed", ["inputs_digest", "authoring_digest"])
def test_stars_receipt_requires_matching_root_digests_for_implicit_rebind(reused, changed):
    run_page(
        STARS_PAGE
        + f"const reused={json.dumps(reused)}, changed={json.dumps(changed)};"
        + r"""
if(reused) base.stars={settings:structuredClone(servedState.stars_defaults),settings_sha256:'initial'};
await ready();
if(!reused) edit('starsSeed',4);
await $('starsApply').onclick(); const sent=posts.at(-1).stars.settings;
edit('starsAmount',63);
const original=structuredClone(starsDraft.base), before=servedState.inputs_digest;
const row = reused ? base : advance({stars:{settings:structuredClone(sent),settings_sha256:'new'}});
const publishedInputs = reused ? before : 'published inputs';
servedState.inputs_digest=publishedInputs;
servedState.action={running:false,name:'effects',error:null,result:{
  revision:row.revision, parent:reused?null:base.revision, reused, stars:structuredClone(row.stars),
  developed_id:servedState.developed_id,base_manifest_sha256:base.revision_manifest_sha256,
  revision_manifest_sha256:row.revision_manifest_sha256,inputs_digest:publishedInputs}};
servedState[changed]='external root edit';
await refresh(); await view(row);
assert.match($('starsDraftStatus').textContent,/Stale/);
assert.deepEqual(starsDraft.base,original);
assert.equal($('starsApply').disabled,true);
await $('starsApply').onclick(); assert.equal(posts.length,1);
assert.equal($('starsRebind').disabled,false); await $('starsRebind').onclick();
assert.doesNotMatch($('starsDraftStatus').textContent,/Stale/);
assert.equal($('starsAmount').value,'63');
if(!reused){$('starsCandidate').checked=true;$('starsCandidate').onchange();}
await $('starsApply').onclick();
assert.equal(posts.at(-1)[changed],'external root edit');assert.equal(posts.at(-1).stars.settings.amount,.63);
"""
    )


def test_history_selected_during_completion_poll_stays_read_only():
    run_page(
        STARS_PAGE
        + r"""
const working=advance();servedState.accepted_revision=working.revision;
await ready();edit('starsEnabled',true);await $('starsApply').onclick();
const normal=fetch; let resume;
globalThis.fetch=async(path,options)=>{
 const response=await normal(path,options);
 if(path==='/api/state') return {...response,json:()=>new Promise(resolve=>{resume=()=>resolve(structuredClone(servedState));})};
 return response;
};
const poll=complete(posts.at(-1).stars.settings);
while(!resume) await Promise.resolve();
await view(base);
assert.equal($('viewRevision').value,base.revision);
resume(); await poll;
assert.equal($('viewRevision').value,base.revision);
assert.equal($('starsApply').disabled,true);assert.equal($('starsDisable').disabled,true);
await $('starsApply').onclick(); await $('starsDisable').onclick(); assert.equal(posts.length,1);
"""
    )


def test_stars_next_pattern_preserves_signed_zero_in_posted_json():
    run_page(
        STARS_PAGE
        + r"""
const saved=structuredClone(servedState.stars_defaults);
saved.amount=-0;saved.depth.amount=-0;saved.relief.lift_ev=-0;
saved.relief.lift_oval={type:'oval',center_xy:[-0,3.5],radii_xy:[3,2],rotation_degrees:-0,softness:.5};
base.stars={settings:saved};
let body;const normal=fetch;
globalThis.fetch=(path,options)=>{if(path==='/api/action')body=options.body;return normal(path,options);};
await ready();await $('starsNextPattern').onclick();await $('starsApply').onclick();
const actual=JSON.parse(body).stars.settings;
assert.equal(actual.seed,saved.seed+1);assert.deepEqual(actual,{...saved,seed:saved.seed+1});
assert.match(body,/"amount":-0\.0/); assert.match(body,/"lift_ev":-0\.0/);assert.match(body,/"rotation_degrees":-0\.0/);
assert.equal(actual.relief.shade_oval,null);
"""
    )


def test_pattern_preview_rechecks_admitted_source_before_render(tmp_path, monkeypatch):
    from blackmask import viewer

    project, _, _ = fixture_project(tmp_path)
    with running(project) as server:
        info = server.snapshot()
        row = _row(info, info["working_revision"])
        fields = {
            "revision": row["revision"],
            "revision_manifest_sha256": row["revision_manifest_sha256"],
            "inputs_digest": info["inputs_digest"],
            "developed_id": info["developed_id"],
            "crop_xyxy": [0, 0, 6, 4],
            "background_pattern": target_settings(),
        }
        normalize = viewer.normalize_background_pattern

        def race(*args):
            settings = normalize(*args)
            path = project / "source.json"
            path.write_bytes(path.read_bytes() + b"\n")
            return settings

        monkeypatch.setattr(viewer, "normalize_background_pattern", race)
        with patch.object(server, "_image_png", wraps=server._image_png) as render:
            status, payload, _ = http(server, "/api/background-pattern-preview", "POST", fields)
            assert status == 409, payload
            render.assert_not_called()


def test_pattern_admission_refuses_underreported_source_dimensions_without_decode(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    with running(project) as server:
        snapshot = server.snapshot()
        row = _row(snapshot, snapshot["working_revision"])
        source_path = project / "source.json"
        source = json.loads(source_path.read_bytes())
        source["metadata"].update(width=2, height=2)
        source_path.write_text(json.dumps(source))
        with patch.object(
            tifffile.TiffPage, "asarray", autospec=True, side_effect=tifffile.TiffPage.asarray
        ) as decode:
            status, payload, _ = http(
                server,
                "/api/background-pattern-preview",
                "POST",
                {
                    "revision": row["revision"],
                    "revision_manifest_sha256": row["revision_manifest_sha256"],
                    "inputs_digest": snapshot["inputs_digest"],
                    "developed_id": snapshot["developed_id"],
                    "crop_xyxy": [0, 0, 2, 2],
                    "background_pattern": target_settings(),
                },
            )
            assert status == 409 and "dimensions differ" in json.loads(payload)["error"]
            decode.assert_not_called()
