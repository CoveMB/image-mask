"""Exercise shipped finishing controls with the existing controlled DOM and transport."""

import json

from test_viewer_page import run_page

from blackmask.film_grain import default_film_grain_settings
from blackmask.surface_texture import default_surface_texture_settings


def _start():
    return (
        "servedState.surface_texture_defaults = "
        + json.dumps(default_surface_texture_settings())
        + ";\nservedState.film_grain_defaults = "
        + json.dumps(default_film_grain_settings())
        + r""";
globalThis.crypto = require('node:crypto').webcrypto;
servedState.revisions[0].hard_protection_sha256 = 'b'.repeat(64);
const baseline = structuredClone(servedState.revisions[0]);
const temporaryPNG = 'iVBORw0KGgo=';
function input(id, value) { $(id).value = value; $(id).oninput(); }
function answer(payload) { return {ok:true,json:async()=>payload}; }
"""
    )


def test_finishing_previews_check_the_current_epoch_and_sibling_drafts_need_explicit_rebind():
    run_page(
        _start()
        + r"""
const transport = fetch, previews = [], actions = [];
globalThis.fetch = async (path, options) => {
  if (path === '/api/result-finish-preview') {
    const request = JSON.parse(options.body);
    return new Promise(resolve => previews.push({request, resolve}));
  }
  if (path === '/api/action') {
    actions.push(JSON.parse(options.body));
    servedState.action = {running:true,name:'effects',error:null,result:null};
  }
  return transport(path, options);
};
const respond = ({request, resolve}) => resolve(answer({...request, display_dimensions_wh:[100,100], scale_xy:[1,1],
  png_base64:temporaryPNG, label:'Affected area overlay · Amount excluded'}));
await ready();
assert.equal($('surfaceTextureAmount').value, '15');
assert.equal($('filmGrainSize').value, '1.5');
input('filmGrainAmount', '38');
$('filmGrainSeed').value='4294967295';await $('filmGrainNextVariation').onclick();
assert.equal($('filmGrainSeed').value, '0');
$('surfaceTextureEnabled').checked=true;$('surfaceTextureEnabled').oninput();
input('surfaceTextureBlend','screen');
const oldPreview = $('surfaceTextureAffectedArea').onclick();
assert.equal(previews[0].request.view, 'area');
input('surfaceTextureAmount', '50');
respond(previews[0]);await oldPreview;
assert.equal($('surfaceTexturePreviewPanel').hidden, true);
const currentPreview = $('surfaceTextureAffectedArea').onclick();
assert.equal(previews[1].request.draft.settings.amount, .5);
assert(previews[1].request.draft_version > previews[0].request.draft_version);
respond(previews[1]);await currentPreview;
assert.equal($('surfaceTexturePreviewPanel').hidden, false);
assert.match($('surfaceTexturePreviewLabel').textContent, /Amount excluded/);
assert.equal(actions.length, 0);
$('surfaceTextureCandidate').checked=true;
await $('surfaceTextureApply').onclick();
const request = actions[0];
assert.deepEqual(request.scope_xyxy, [0,0,100,100]);
assert.equal(request.candidate_comparison,false);
assert.equal(request.surface_texture.settings.amount, .5);
assert.equal(request.surface_texture.settings.tone_curve, undefined);
assert.deepEqual(request.surface_texture.material, {kind:'builtin',id:'fine-paper-v1'});
assert.equal(request.film_grain, undefined);
const finishRecord = {settings:request.surface_texture.settings, settings_sha256:'c'.repeat(64),
  area_sha256:'d'.repeat(64), material_sha256:'e'.repeat(64), material_descriptor_sha256:'f'.repeat(64)};
const row = {...baseline, revision:'rev-002', revision_manifest_sha256:'1'.repeat(64),
  surface_texture:finishRecord, surface_texture_area:request.surface_texture.clear_area,
  surface_material:{source_kind:'builtin',builtin_id:'fine-paper-v1',display_name:'Fine paper',canonical_png_sha256:'e'.repeat(64)}};
servedState.revisions.unshift(row);
servedState.working_revision=row.revision;
servedState.action={running:false,name:'effects',error:null,result:{revision:row.revision,parent:'rev-001',developed_id:'master',
  base_manifest_sha256:baseline.revision_manifest_sha256,revision_manifest_sha256:row.revision_manifest_sha256,surface_texture:finishRecord}};
await refresh();
for (let i=0;i<30&&imageLoading;i++) await Promise.resolve();
assert.equal($('surfaceTexturePreviewPanel').hidden, true);
assert.equal($('surfaceTextureDraftStatus').textContent, '');
assert.equal($('filmGrainAmount').value, '38');
assert.match($('filmGrainDraftStatus').textContent, /Use draft with current revision/);
assert.equal($('filmGrainApply').disabled, true);
await $('filmGrainRebind').onclick();
assert.equal($('filmGrainAmount').value, '38');
assert.equal($('filmGrainCandidate').checked, false);
assert.equal($('filmGrainApply').disabled, true);
$('filmGrainCandidate').checked=true;$('filmGrainCandidate').onchange();
assert.equal($('filmGrainApply').disabled, false);
"""
    )


def test_finish_previews_serialize_requests_and_allow_retry():
    run_page(
        _start()
        + r"""
const transport = fetch, previews = [];
globalThis.fetch = async (path, options) => {
  if (path !== '/api/result-finish-preview') return transport(path, options);
  const request = JSON.parse(options.body);
  return new Promise(resolve => previews.push({request, resolve}));
};
function respond(index, label) {
  const {request, resolve} = previews[index], [x0,y0,x1,y1] = request.crop_xyxy;
  resolve(answer({...request, display_dimensions_wh:[x1-x0,y1-y0], scale_xy:[1,1],
    png_base64:temporaryPNG, label}));
}
await ready();
const first = $('filmGrainPreview').onclick();
const duplicate = $('filmGrainPreview').onclick();
const otherView = $('filmGrainAffectedArea').onclick();
const otherEffect = $('surfaceTexturePreview').onclick();
assert.equal(previews.length, 1);
for (const prefix of ['surfaceTexture', 'filmGrain']) {
  assert.equal($(prefix + 'Preview').disabled, true);
  assert.equal($(prefix + 'AffectedArea').disabled, true);
}
respond(0, 'First response');
await Promise.all([first, duplicate, otherView, otherEffect]);
assert.equal($('filmGrainPreviewPanel').hidden, false);
assert.match($('filmGrainPreviewLabel').textContent, /^First response/);
assert.equal($('filmGrainAffectedArea').disabled, false);

const oldCrop = $('filmGrainPreview').onclick();
$('crop').value = '10,20,50,60';
await $('cropApply').onclick();
const afterCrop = $('filmGrainAffectedArea').onclick();
assert.equal(previews.length, 2);
assert.equal($('filmGrainAffectedArea').disabled, true);
respond(1, 'Old crop');
await Promise.all([oldCrop, afterCrop]);
assert.equal($('filmGrainPreviewPanel').hidden, true);

const area = $('filmGrainAffectedArea').onclick();
assert.equal(previews[2].request.view, 'area');
respond(2, 'New view');
await area;
assert.match($('filmGrainPreviewLabel').textContent, /^New view · native crop 10,20,50,60$/);

const failed = $('filmGrainAffectedArea').onclick();
previews[3].resolve({ok:false,json:async()=>({error:'Preview busy'})});
await failed;
assert.match($('message').textContent, /Preview busy/);
assert.equal($('filmGrainAffectedArea').disabled, false);
const retry = $('filmGrainAffectedArea').onclick();
respond(4, 'Retry');
await retry;
assert.match($('filmGrainPreviewLabel').textContent, /^Retry/);
"""
    )


def test_surface_import_binds_the_pending_token_and_discards_only_the_matching_selection():
    run_page(
        _start()
        + r"""
const transport=fetch, imports=[], discards=[], finishes=[];
globalThis.fetch = async (path, options) => {
  if (path === '/api/surface-material-validate') {
    const request=JSON.parse(options.body);
    return new Promise(resolve=>imports.push({request,resolve}));
  }
  if (path === '/api/surface-material-discard') {
    discards.push(JSON.parse(options.body));return answer({discarded:true});
  }
  if (path === '/api/result-finish-preview') {
    const request=JSON.parse(options.body);finishes.push(request);
    return answer({...request,display_dimensions_wh:[100,100],scale_xy:[1,1],label:'Unapplied',png_base64:temporaryPNG});
  }
  return transport(path,options);
};
const file = {name:'paper.png',size:8,arrayBuffer:async()=>new Uint8Array([137,80,78,71,13,10,26,10]).buffer};
const inputFile=$('surfaceMaterialFile');
const respond=(index,token)=>{
  const {request,resolve}=imports[index];
  resolve(answer({owner:request.owner,generation:request.generation,token,canonical_png_sha256:'a'.repeat(64),
    width:12,height:15,png_base64:temporaryPNG}));
};
await ready();
inputFile.files=[file];const first=inputFile.onchange();
for(let i=0;i<15&&imports.length<1;i++)await Promise.resolve();
assert.equal(imports[0].request.display_name,'paper.png');
assert.equal(imports[0].request.png_base64,temporaryPNG);
await $('surfaceMaterialCancel').onclick();
inputFile.files=[file];const second=inputFile.onchange();
for(let i=0;i<15&&imports.length<2;i++)await Promise.resolve();
assert.equal(imports[0].request.owner,imports[1].request.owner);
assert(imports[1].request.generation>imports[0].request.generation);
respond(1,'B'.repeat(43));await second;
respond(0,'A'.repeat(43));await first;
assert.deepEqual(discards,[{owner:imports[0].request.owner,generation:imports[0].request.generation,token:'A'.repeat(43)}]);
assert.match($('surfaceMaterialStatus').textContent,/paper\.png.*12 × 15/);
await $('surfaceTexturePreview').onclick();
assert.deepEqual(finishes[0].draft.material,{kind:'token',owner:imports[1].request.owner,
 generation:imports[1].request.generation,token:'B'.repeat(43),canonical_png_sha256:'a'.repeat(64)});
await $('surfaceMaterialCancel').onclick();
assert.equal(discards.at(-1).token,'B'.repeat(43));
await $('surfaceTexturePreview').onclick();
assert.deepEqual(finishes[1].draft.material,{kind:'builtin',id:'fine-paper-v1'});
"""
    )


def test_surface_replacement_recovers_from_cancellation_and_unknown_intake():
    run_page(
        _start()
        + r"""
const transport = fetch, uploads = [], discards = [];
globalThis.fetch = async (path, options) => {
  if (path === '/api/surface-material-validate') {
    const request = JSON.parse(options.body);
    return new Promise((resolve, reject) => uploads.push({request, resolve, reject}));
  }
  if (path === '/api/surface-material-discard') {
    discards.push(JSON.parse(options.body));
    return answer({discarded:true});
  }
  return transport(path, options);
};
const file = {name:'paper.png',size:8,arrayBuffer:async()=>Uint8Array.from(atob(temporaryPNG), ch=>ch.charCodeAt(0)).buffer};
function choose(source) {
  $('surfaceMaterialFile').files = [source];
  return $('surfaceMaterialFile').onchange();
}
async function startUpload() {
  const index = uploads.length, done = choose(file);
  for (let i=0; i<15 && uploads.length===index; i++) await Promise.resolve();
  assert.equal(uploads.length, index + 1);
  return {...uploads[index], done};
}
function stage({request, resolve}, letter) {
  resolve(answer({owner:request.owner,generation:request.generation,token:letter.repeat(43),
    canonical_png_sha256:'a'.repeat(64),width:12,height:15,png_base64:temporaryPNG}));
}
await ready();
const first = await startUpload();
stage(first, 'A');
await first.done;

let finishRead;
const localRead = choose({...file, arrayBuffer:()=>new Promise(resolve=>{finishRead=resolve;})});
await $('surfaceMaterialCancel').onclick();
finishRead(await file.arrayBuffer());
await localRead;
assert.equal(uploads.length, 1);
assert.equal($('surfaceMaterialChoice').value, 'token');

const invalid = await startUpload();
invalid.resolve({ok:false,json:async()=>({error:'Invalid PNG'})});
await invalid.done;
assert.match($('message').textContent, /Invalid PNG/);
assert.equal($('surfaceMaterialChoice').value, 'token');
assert.deepEqual(discards, []);

const canceled = await startUpload();
await $('surfaceMaterialCancel').onclick();
assert.equal($('surfaceMaterialChoice').value, 'builtin');
assert.equal($('surfaceMaterialImage').hidden, true);
stage(canceled, 'B');
await canceled.done;
assert.deepEqual(discards.map(({token}) => token), ['A'.repeat(43), 'B'.repeat(43)]);
assert.equal($('surfaceMaterialChoice').value, 'builtin');

const staged = await startUpload();
stage(staged, 'C');
await staged.done;
const interrupted = await startUpload();
interrupted.reject(Error('Connection lost'));
await interrupted.done;
assert.match($('message').textContent, /Connection lost/);
assert.equal($('surfaceMaterialChoice').value, 'builtin');
assert.equal(discards.at(-1).token, 'C'.repeat(43));
"""
    )


def test_finish_component_reload_preserves_clear_shapes_and_off_comparisons_are_exclusive():
    run_page(
        _start()
        + r"""
const transport=fetch, imagePaths=[];
globalThis.fetch = async (path, options) => {
  if(path.startsWith('/image/')) {
    imagePaths.push(path);
    return transport(path.replace(/\/(surface-texture|film-grain)-off$/, ''),options);
  }
  return transport(path,options);
};
const emptyArea={regions:[],protection:[]};
const film={settings:{...servedState.film_grain_defaults,enabled:true},settings_sha256:'c'.repeat(64),area_sha256:'d'.repeat(64)};
const surface={settings:{...servedState.surface_texture_defaults,enabled:true},settings_sha256:'e'.repeat(64),area_sha256:'f'.repeat(64)};
const both={film_grain:film,film_grain_area:emptyArea,surface_texture:surface,surface_texture_area:emptyArea};
Object.assign(servedState.revisions[0],both);
await ready();
input('filmGrainAmount','38');
$('filmGrainFeather').value='2';$('filmGrainRectangle').value='10,20,21,29';
await $('filmGrainAddRectangle').onclick();
const options=Array.from($('filmGrainRegions').options, option=>option.value);
assert.equal(options.length,1);
assert.equal($('surfaceTextureRegions').options.length,0);
const revision='rev-002';
servedState.revisions.unshift({...baseline,...both,revision,revision_manifest_sha256:'1'.repeat(64),
  film_grain:{...film,settings:{...film.settings,amount:.41},settings_sha256:'2'.repeat(64)}});
servedState.working_revision=revision;
await refresh();
for(let i=0;i<20&&imageLoading;i++)await Promise.resolve();
assert.match($('filmGrainDraftStatus').textContent,/Stale draft/);
assert.equal($('filmGrainRebind').disabled,true);
$('viewRevision').value=revision;await loadImage();
await $('filmGrainReloadSettings').onclick();
assert.equal($('filmGrainAmount').value,'41');
assert.deepEqual(Array.from($('filmGrainRegions').options, option=>option.value),options);
assert.equal($('filmGrainRebind').disabled,false);
await $('filmGrainRebind').onclick();
$('surfaceTextureCompare').checked=true;await $('surfaceTextureCompare').onchange();
assert(imagePaths.at(-1).endsWith('/surface-texture-off'));
assert.match($('shadingStatus').textContent,/Surface texture OFF comparison.*Film grain ON/);
$('filmGrainCompare').checked=true;await $('filmGrainCompare').onchange();
assert.equal($('surfaceTextureCompare').checked,false);
assert(imagePaths.at(-1).endsWith('/film-grain-off'));
$('panel').value='black';await loadImage();
assert.match($('shadingStatus').textContent,/without Surface texture and Film grain/);
assert.equal(posts.length,0);
"""
    )


def test_stale_finish_reload_refreshes_the_clean_sibling_before_preview():
    run_page(
        _start()
        + r"""
const transport = fetch, previews = [];
globalThis.fetch = async (path, options) => {
  if (path !== '/api/result-finish-preview') return transport(path, options);
  const request = JSON.parse(options.body);
  previews.push(request);
  return answer({...request, display_dimensions_wh:[100,100], scale_xy:[1,1],
    png_base64:temporaryPNG, label:'Unapplied'});
};
await ready();
input('filmGrainAmount', '38');
$('surfaceTextureFeather').value = '2';
$('surfaceTextureRectangle').value = '10,20,21,29';
await $('surfaceTextureAddRectangle').onclick();
const grainArea = {regions:[{id:'saved-grain-clear',shape:'rectangle',xyxy:[2,3,8,9],feather_px:1}],protection:[]};
const surfaceArea = {regions:[],protection:[]};
const surfaceSettings = {...servedState.surface_texture_defaults, amount:.62};
const materialHash = 'd'.repeat(64);
const revision = 'rev-002';
servedState.revisions.unshift({...baseline, revision, revision_manifest_sha256:'1'.repeat(64),
  film_grain:{settings:{...servedState.film_grain_defaults,amount:.41},settings_sha256:'2'.repeat(64),area_sha256:'3'.repeat(64)},
  film_grain_area:grainArea,
  surface_texture:{settings:surfaceSettings,settings_sha256:'4'.repeat(64),area_sha256:'5'.repeat(64),
    material_sha256:materialHash,material_descriptor_sha256:'6'.repeat(64)},
  surface_texture_area:surfaceArea,
  surface_material:{display_name:'Saved paper',canonical_png_sha256:materialHash}});
servedState.working_revision = revision;
await refresh();
$('viewRevision').value = revision;
await loadImage();
await $('filmGrainReloadSettings').onclick();
await $('surfaceTextureReloadArea').onclick();

assert.deepEqual(Array.from($('filmGrainRegions').options, option=>option.value), ['regions:saved-grain-clear']);
assert.equal($('surfaceTextureAmount').value, '62');
assert.match($('surfaceMaterialStatus').textContent, /Saved paper/);
await $('filmGrainPreview').onclick();
await $('surfaceTexturePreview').onclick();
assert.equal(previews[0].revision, revision);
assert.deepEqual(previews[0].draft.clear_area, grainArea);
assert.equal(previews[1].revision, revision);
assert.deepEqual(previews[1].draft.settings, surfaceSettings);
assert.deepEqual(previews[1].draft.material, {kind:'saved',canonical_png_sha256:materialHash});
"""
    )
