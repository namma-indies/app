"""Capture contracts and publication regressions; DB cases use existing test fixtures."""
import io
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.capture_contracts import (AnimalGroup, CaptureReview, MultiCompletion,
    MultiURLRequest, MULTI_PIPELINE_VERSION, SourceFrame)
from app.capture_jobs import (claim_capture_job, complete_capture_job, fail_capture_job,
    multi_lease, upload_urls)
from app.captures import validate_groups
from app.config import settings
from app.media_jobs import Failure, claim_job
from tests.test_media_jobs import FakeConnection, lease_row


def result(needs_review=False, count=2):
    source = SourceFrame(photo_id=uuid4(),width=100,height=80,phash="0123456789abcdef",
        dog_confidence=0.9,cat_confidence=0.8)
    instances = [{"index":n,"source_photo_id":source.photo_id,"track_id":f"track-{n}",
        "species":"dog" if n == 0 else "cat","confidence":0.9,"bbox":(1,1,9,9),
        "crop_bbox":(0,0,10,10),"width":10,"height":10,"phash":"0123456789abcdef",
        "vector":[1.0 if i == n else 0.0 for i in range(2152)]} for n in range(count)]
    return MultiCompletion(lease_token="x"*43,pipeline_version=MULTI_PIPELINE_VERSION,
        model="miewid-msv3",frames=[source],instances=instances,needs_review=needs_review)


@pytest.mark.parametrize("change", [
    {"vector":[0.0]*2152},{"vector":[float("nan")]*2152},
    {"bbox":(0,0,200,20)},{"crop_bbox":(0,0,200,20)},
    {"species":"fox"},{"width":999},{"index":96},
])
def test_invalid_instance_rejected(change):
    body = result().model_dump()
    body["instances"][0].update(change)
    with pytest.raises(ValidationError):
        MultiCompletion.model_validate(body)


@pytest.mark.parametrize("value,expected", [(None, None), ("", None), ("  \t ", None), ("  Kaju  ", "Kaju"), ("ಕಾಜು", "ಕಾಜು"), ("a" * 80, "a" * 80)])
def test_known_name_normalizes_optional_contributor_claim(value, expected):
    from app.capture_contracts import AnimalDetails
    assert AnimalDetails(known_name=value).known_name == expected
    assert AnimalGroup(instance_ids=[uuid4()], known_name=value).known_name == expected
    assert AnimalDetails().known_name is None


@pytest.mark.parametrize("value", ["a" * 81, "Ka\nju", "Ka\x00ju", 42, ["Kaju"]])
def test_known_name_rejects_invalid_values(value):
    from app.capture_contracts import AnimalDetails
    with pytest.raises(ValidationError):
        AnimalDetails(known_name=value)


def test_no_animal_and_embedding_failure_are_distinct():
    assert not result(count=0).instances
    body = result().model_dump()
    body["instances"][0]["vector"] = None
    assert MultiCompletion.model_validate(body).instances[0].vector is None


def test_track_cannot_mix_covisible_animals_or_species():
    body = result().model_dump()
    body["instances"][1]["track_id"] = "track-0"
    with pytest.raises(ValidationError):
        MultiCompletion.model_validate(body)
    body["instances"][1]["species"] = "dog"
    with pytest.raises(ValidationError):
        MultiCompletion.model_validate(body)


def test_review_requires_exact_nonoverlapping_partition():
    a,b,source = uuid4(),uuid4(),uuid4()
    rows = [{"id":a,"source_photo_id":source,"species":"dog"},
            {"id":b,"source_photo_id":source,"species":"dog"}]
    validate_groups(rows,[AnimalGroup(instance_ids=[a]),AnimalGroup(instance_ids=[b])])
    for groups in ([AnimalGroup(instance_ids=[a])],[AnimalGroup(instance_ids=[a,b])]):
        with pytest.raises(HTTPException):
            validate_groups(rows,groups)
    with pytest.raises(ValidationError):
        CaptureReview(revision=0,groups=[{"instance_ids":[a,a]}])
    rows[1]["source_photo_id"] = uuid4()
    rows[1]["species"] = "cat"
    # Species belongs to the animal now: one box called a cat in one frame
    # can still be the same dog, and the group says which.
    validate_groups(rows,[AnimalGroup(instance_ids=[a,b],species="dog")])
    validate_groups(rows,[AnimalGroup(instance_ids=[a,b])])


def test_review_can_leave_out_a_box_that_is_not_an_animal():
    # A doubled box on one dog (#105): the second is excluded, not a second dog.
    a,b,source = uuid4(),uuid4(),uuid4()
    rows = [{"id":a,"source_photo_id":source,"species":"dog"},
            {"id":b,"source_photo_id":source,"species":"dog"}]
    validate_groups(rows,[AnimalGroup(instance_ids=[a])],[b])
    validate_groups(rows,[],[a,b])
    for groups,excluded in (([AnimalGroup(instance_ids=[a])],[]),([AnimalGroup(instance_ids=[a,b])],[b])):
        with pytest.raises(HTTPException):
            validate_groups(rows,groups,excluded)
    for bad in ({"groups":[{"instance_ids":[a]}],"excluded_instance_ids":[a]},
                {"groups":[],"excluded_instance_ids":[]}):
        with pytest.raises(ValidationError):
            CaptureReview(revision=0,**bad)


async def test_v1_and_v2_claims_are_disjoint():
    old,new = FakeConnection(),FakeConnection()
    await claim_job(old,"old")
    await claim_capture_job(new,"new")
    old_query = next((q,args) for q,args in old.calls if "FOR UPDATE SKIP LOCKED" in q)
    new_query = next((q,args) for q,args in new.calls if "FOR UPDATE SKIP LOCKED" in q)
    assert old_query[1][0] != new_query[1][0]
    assert "capture_id IS NOT NULL" in new_query[0]
    assert "sighting_id IS NOT NULL" in old_query[0]


async def test_v2_lease_rejects_legacy_job():
    conn = FakeConnection(lease_row(capture_id=None))
    with pytest.raises(HTTPException):
        await multi_lease(conn,conn.job["id"],"x"*43)


async def test_v2_slots_are_bounded_and_lease_scoped():
    conn = FakeConnection(lease_row(capture_id=uuid4(),pipeline_version=MULTI_PIPELINE_VERSION))
    storage = SimpleNamespace(put_url=AsyncMock(return_value="put"),urls=AsyncMock(return_value=[]))
    body = MultiURLRequest(lease_token="x"*43,uploads=[{"kind":"evidence","index":0,
        "original_bytes":50,"thumbnail_bytes":10}])
    response = await upload_urls(conn,storage,conn.job["id"],body)
    assert response["uploads"][0]["kind"] == "evidence"
    assert conn.job["lease_token_hash"] in storage.put_url.call_args_list[0].args[0]
    with pytest.raises(ValidationError):
        MultiURLRequest(lease_token="x"*43,uploads=[{"kind":"frame","index":48,
            "original_bytes":50,"thumbnail_bytes":10}])


async def test_cpu_fallback_uses_multi_adapter_and_fenced_completion(monkeypatch):
    import numpy as np
    from app import analyse, capture_cpu
    from app.detect_reid import AnimalDetection
    from app.tracking import SamplingCoverage, associate_frames, make_frame
    from tests.test_media_jobs import FakePool
    source_id = uuid4()
    detection = AnimalDetection(detection_index=0,species="dog",confidence=0.9,
        raw_box=(1,1,9,9),crop_box=(0,0,10,10))
    frame = make_frame("photo:0",0,None,100,80,0.9,0,[(detection,np.array([1.0]+[0.0]*2151),None)])
    analysis = associate_frames((frame,),SamplingCoverage("photos",1,1,None,None,None,12,12,True))
    monkeypatch.setattr(analyse,"analyse_photos",lambda raw,**kw:analysis)
    monkeypatch.setattr(capture_cpu,"evidence_photo",lambda raw,box:SimpleNamespace(
        original=b"crop",thumbnail=b"thumb",content_type="image/webp",width=10,height=10,phash="0123456789abcdef"))
    monkeypatch.setattr(capture_cpu,"capture_sources",AsyncMock(return_value=[{
        "photo_id":source_id,"s3_key":"source","width":100,"height":80,"phash":"0123456789abcdef"}]))
    monkeypatch.setattr(capture_cpu,"upload_urls",AsyncMock())
    monkeypatch.setattr(capture_cpu,"multi_lease",AsyncMock(return_value={"payload":{"slots":{"evidence:0":{"key":"staged"}}}}))
    finish = AsyncMock()
    monkeypatch.setattr(capture_cpu,"complete_capture_job",finish)
    storage = SimpleNamespace(get=AsyncMock(return_value=b"source"),put=AsyncMock())
    await capture_cpu.cpu_process_capture(FakePool(FakeConnection()),storage,{"kind":"photo","id":uuid4()},"x"*43)
    completion = finish.await_args.args[3]
    assert finish.await_args.kwargs["cpu"] is True
    assert completion.pipeline_version == MULTI_PIPELINE_VERSION
    assert completion.instances[0].source_photo_id == source_id
    assert not completion.needs_review
    # The CPU path speaks the same grouping contract as a current worker.
    (track,) = completion.tracks
    assert track.confident and track.species == "dog" and track.representative_index == 0
    assert completion.instances[0].dog_score is None  # a synthetic detection measured none
    assert storage.put.await_count == 2


async def seed(conn,body,kind="photo"):
    oid,cid,jid = uuid4(),uuid4(),uuid4()
    await conn.execute("INSERT INTO observers(id) VALUES($1)",oid)
    await conn.execute("INSERT INTO captures(id,observer_id,kind,captured_at,attrs,processing_state,clip_s3_key) VALUES($1,$2,$3,now(),'{\"note\":\"shared\"}','processing',$4)",cid,oid,kind,
        f"captures/{cid}/clip.mp4" if kind == "video" else None)
    if kind == "photo":
        for f in body.frames:
            await conn.execute("INSERT INTO photos(id,capture_id,s3_key,width,height,phash) VALUES($1,$2,$3,$4,$5,$6)",
                f.photo_id,cid,f"source/{f.photo_id}.webp",f.width,f.height,f.phash)
    from app.media_jobs import token_hash
    await conn.execute("""INSERT INTO jobs(id,capture_id,kind,pipeline_version,status,lease_owner,
        lease_token_hash,lease_expires_at,attempts) VALUES($1,$2,$3,$4,'running','gpu:test',$5,now()+interval '5 minutes',1)""",
        jid,cid,kind,MULTI_PIPELINE_VERSION,token_hash(body.lease_token))
    storage = SimpleNamespace(put_url=AsyncMock(return_value="put"),
        urls=AsyncMock(side_effect=lambda keys,**kw:["signed:"+k for k in keys]),publish_checked=AsyncMock())
    if body.instances:
        await upload_urls(conn,storage,jid,MultiURLRequest(lease_token=body.lease_token,uploads=[{
            "kind":"evidence","index":i.index,"original_bytes":50,"thumbnail_bytes":10} for i in body.instances]))
    return oid,cid,jid,storage


async def test_private_status_returns_source_dimensions_without_signing_original():
    from app.captures import status
    from app.routes.capture import get_capture
    cid, source_id, instance_id, observer_id = uuid4(), uuid4(), uuid4(), uuid4()
    capture = {"id": cid, "processing_state": "needs_review", "revision": 1,
        "captured_at": datetime.now(timezone.utc), "date_precision": "exact", "attrs": {}, "review_groups": []}
    row = {"id": instance_id, "source_photo_id": source_id, "track_id": "track-0",
        "sighting_id": None, "species": "dog", "confidence": 0.9,
        "bbox": [20, 40, 80, 100], "crop_bbox": [10, 20, 110, 120],
        "timestamp_ms": 1500, "s3_key": "crop.webp", "source_key": "source.webp",
        "source_width": 200, "source_height": 400, "details": {}}
    # Instances, the receipt's sightings, notes added later, transcripts, sounds being transcribed
    # again, open voice-note suggestions.
    # The worker's stored tracks come second (none: an older worker).
    conn = SimpleNamespace(fetch=AsyncMock(side_effect=[[row], [], [], [], [], [], []]), fetchrow=AsyncMock(return_value=None))
    storage = SimpleNamespace(urls=AsyncMock(side_effect=lambda keys: ["signed:" + key for key in keys]))
    response = await status(conn, storage, capture)
    evidence = response.model_dump(mode="json")["instances"][0]
    assert evidence["source_width"] == 200 and evidence["source_height"] == 400
    assert evidence["source_thumb_url"] == "signed:source_thumb.webp"
    assert evidence["bbox"] == row["bbox"] and evidence["crop_bbox"] == row["crop_bbox"]
    query = conn.fetch.call_args_list[0].args[0]
    assert "src.width AS source_width" in query and "src.height AS source_height" in query
    storage.urls.assert_awaited_once_with(["crop.webp", "crop_thumb.webp", "source_thumb.webp"])
    storage.urls.reset_mock()
    with pytest.raises(HTTPException) as exc:
        await get_capture(cid, observer_id, conn, storage)
    assert exc.value.status_code == 404
    storage.urls.assert_not_awaited()


@pytest.mark.parametrize("name,expected", [("  Kaju  ", "Kaju"), ("   ", None), (None, None)])
async def test_published_name_edits_only_replace_details_without_matching(monkeypatch, name, expected):
    import json
    from app import matching
    from app.captures import publish_groups
    a, b, source, capture_id = [uuid4() for _ in range(4)]
    rows = [{"id": iid, "sighting_id": uuid4(), "source_photo_id": source,
        "species": species, "phash": "0123456789abcdef", "vec": None,
        "confidence": 0.9, "evidence_photo_id": uuid4(), "track_id": f"track-{species}",
        "bbox": [1, 1, 9, 9], "source_width": 100, "source_height": 80}
        for iid, species in [(a, "dog"), (b, "cat")]]
    conn = SimpleNamespace(fetch=AsyncMock(side_effect=[rows, []]), execute=AsyncMock())
    resolve = AsyncMock()
    monkeypatch.setattr(matching, "resolve_sighting", resolve)
    capture = {"id": capture_id, "published_at": datetime.now(timezone.utc), "attrs": {"note": "shared"}}
    groups = [AnimalGroup(instance_ids=[iid], known_name=name) for iid in [a, b]]
    assert await publish_groups(conn, capture, groups) == [row["sighting_id"] for row in rows]
    resolve.assert_not_awaited()
    calls = conn.execute.call_args_list
    sightings = [call for call in calls if "INSERT INTO sightings" in call.args[0]]
    assert len(sightings) == 2
    for call in sightings:
        attrs = json.loads(call.args[3])
        assert attrs.get("known_name") == expected
        assert attrs["note"] == "shared"
        assert ("known_name" in attrs) == (expected is not None)
        assert "DO UPDATE SET attrs=EXCLUDED.attrs" in call.args[0]
    details = [json.loads(call.args[3]) for call in calls if "UPDATE animal_instances" in call.args[0]]
    assert all(item.get("known_name") == expected for item in details)
    review = next(call for call in calls if "review_groups=" in call.args[0])
    assert all(group["known_name"] == expected for group in json.loads(review.args[2]))
    assert all("individual_names" not in call.args[0] and "INSERT INTO individuals" not in call.args[0] for call in calls)


async def test_db_completion_isolated_children_and_replay(migrated_db):
    conn = migrated_db
    body = result()
    oid,cid,jid,storage = await seed(conn,body)
    response = await complete_capture_job(conn,storage,jid,body)
    assert response["outcome"] == "ready"
    children = await conn.fetch("SELECT id,species,vec_miew::text AS vec,vec_miew_model,vec_miew_recipe FROM sightings WHERE capture_id=$1 ORDER BY species",cid)
    assert len(children) == 2
    assert {r["species"] for r in children} == {"dog","cat"}
    assert children[0]["vec"] != children[1]["vec"]
    from app.embed import MODEL_NAME
    from app.reid_recipe import ACTIVE_RECIPE
    assert all((r["vec_miew_model"], r["vec_miew_recipe"]) == (MODEL_NAME, ACTIVE_RECIPE) for r in children)
    assert all(r["recipe"] == ACTIVE_RECIPE for r in await conn.fetch(
        "SELECT e.recipe FROM embeddings e JOIN animal_instances a ON a.id=e.instance_id WHERE a.capture_id=$1", cid))
    assert await conn.fetchval("SELECT count(*) FROM photos WHERE capture_id=$1 AND sighting_id IS NULL",cid) == 1
    assert await conn.fetchval("SELECT count(*) FROM embeddings e JOIN animal_instances a ON a.id=e.instance_id WHERE a.capture_id=$1",cid) == 2
    assert await conn.fetchval("SELECT count(*) FROM match_proposals WHERE sighting_id=ANY($1::uuid[])",[r["id"] for r in children]) == 0
    storage.publish_checked.reset_mock()
    assert (await complete_capture_job(conn,storage,jid,body))["replayed"]
    storage.publish_checked.assert_not_awaited()
    changed = body.model_copy(update={"needs_review":True})
    with pytest.raises(HTTPException):
        await complete_capture_job(conn,storage,jid,changed)


async def test_db_private_review_owner_revision_and_publication(migrated_db):
    from app.routes.capture import review_capture, get_capture
    from app.capture_contracts import CaptureReview
    conn = migrated_db
    body = result(needs_review=True)
    oid,cid,jid,storage = await seed(conn,body)
    await complete_capture_job(conn,storage,jid,body)
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1",cid) == 0
    status = await get_capture(cid,oid,conn,storage)
    assert status.processing_state == "needs_review" and len(status.instances) == 2
    for evidence in status.instances:
        assert (evidence.source_width, evidence.source_height) == (100, 80)
        assert evidence.source_photo_id == body.frames[0].photo_id
        assert evidence.source_thumb_url == f"signed:source/{evidence.source_photo_id}_thumb.webp"
        assert evidence.crop_bbox == (0, 0, 10, 10)
    storage.urls.reset_mock()
    with pytest.raises(HTTPException) as exc:
        await get_capture(cid,uuid4(),conn,storage)
    assert exc.value.status_code == 404
    storage.urls.assert_not_awaited()
    named_groups = [AnimalGroup(instance_ids=g.instance_ids, known_name="  Kaju  ") for g in status.groups]
    review = CaptureReview(revision=status.revision,groups=named_groups,publish=False)
    with pytest.raises(HTTPException) as exc:
        await review_capture(cid,review,uuid4(),conn,storage)
    assert exc.value.status_code == 404
    draft = await review_capture(cid,review,oid,conn,storage)
    assert not draft.sighting_ids
    assert all(g.known_name == "Kaju" for g in draft.groups)
    assert await conn.fetchval("SELECT count(*) FROM individual_names") == 0
    with pytest.raises(HTTPException):
        await review_capture(cid,review,oid,conn,storage)
    published = await review_capture(cid,CaptureReview(revision=draft.revision,groups=draft.groups),oid,conn,storage)
    assert len(published.sighting_ids) == 2
    assert published.processing_state == "ready"
    assert all(i.details.known_name == "Kaju" for i in published.instances)
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1 AND attrs->>'known_name'='Kaju' AND individual_id IS NULL", cid) == 2
    assert await conn.fetchval("SELECT count(*) FROM individuals") == 0
    assert await conn.fetchval("SELECT count(*) FROM individual_names") == 0
    updated_groups = [group.model_copy(update={"condition": "injured" if index == 0 else "healthy", "known_name": None})
                      for index, group in enumerate(published.groups)]
    updated = await review_capture(cid,CaptureReview(revision=published.revision,groups=updated_groups),oid,conn,storage)
    assert updated.sighting_ids == published.sighting_ids
    assert all(g.known_name is None for g in updated.groups)
    assert all(i.details.known_name is None for i in updated.instances)
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1 AND attrs ? 'known_name'", cid) == 0
    for group in updated.groups:
        condition = await conn.fetchval("""SELECT s.attrs->>'condition' FROM sightings s
            JOIN animal_instances a ON a.sighting_id=s.id WHERE a.id=$1""",group.instance_ids[0])
        assert condition == group.condition
    with pytest.raises(HTTPException) as exc:
        await review_capture(cid,CaptureReview(revision=updated.revision,groups=updated.groups,publish=False),oid,conn,storage)
    assert exc.value.status_code == 409


async def test_db_excluded_box_publishes_nothing_and_stays_excluded(migrated_db):
    from app.routes.capture import review_capture
    conn = migrated_db
    body = result(needs_review=True)
    oid,cid,jid,storage = await seed(conn,body)
    await complete_capture_job(conn,storage,jid,body)
    status = await get_capture_status(conn,cid,oid,storage)
    keep,drop = status.instances[0].instance_id,status.instances[1].instance_id
    published = await review_capture(cid,CaptureReview(revision=status.revision,
        groups=[AnimalGroup(instance_ids=[keep])],excluded_instance_ids=[drop]),oid,conn,storage)
    assert published.processing_state == "ready" and len(published.sighting_ids) == 1
    assert published.excluded_instance_ids == [drop]
    assert await conn.fetchval("SELECT sighting_id FROM animal_instances WHERE id=$1",drop) is None
    # Saving details again keeps the box out; it cannot be brought back in.
    again = await review_capture(cid,CaptureReview(revision=published.revision,
        groups=published.groups,excluded_instance_ids=[drop]),oid,conn,storage)
    assert again.sighting_ids == published.sighting_ids
    with pytest.raises(HTTPException) as exc:
        await review_capture(cid,CaptureReview(revision=again.revision,groups=[
            *again.groups,AnimalGroup(instance_ids=[drop])]),oid,conn,storage)
    assert exc.value.status_code == 409


async def test_db_excluding_every_box_discards_the_upload(migrated_db):
    from app.routes.capture import review_capture
    conn = migrated_db
    body = result(needs_review=True)
    oid,cid,jid,storage = await seed(conn,body)
    await complete_capture_job(conn,storage,jid,body)
    status = await get_capture_status(conn,cid,oid,storage)
    every = [i.instance_id for i in status.instances]
    with pytest.raises(HTTPException) as exc:
        await review_capture(cid,CaptureReview(revision=status.revision,groups=[],
            excluded_instance_ids=every,publish=False),oid,conn,storage)
    assert exc.value.status_code == 422
    discarded = await review_capture(cid,CaptureReview(revision=status.revision,groups=[],
        excluded_instance_ids=every),oid,conn,storage)
    assert discarded.processing_state == "no_animal" and not discarded.sighting_ids
    assert sorted(discarded.excluded_instance_ids) == sorted(every) and not discarded.groups
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1",cid) == 0
    with pytest.raises(HTTPException) as exc:
        await review_capture(cid,CaptureReview(revision=discarded.revision,
            groups=[AnimalGroup(instance_ids=every[:1])],excluded_instance_ids=every[1:]),oid,conn,storage)
    assert exc.value.status_code == 409


async def get_capture_status(conn,cid,oid,storage):
    from app.routes.capture import get_capture
    return await get_capture(cid,oid,conn,storage)


async def test_db_noanimal_failure_and_stale_completion(migrated_db):
    conn = migrated_db
    body = result(count=0)
    oid,cid,jid,storage = await seed(conn,body)
    assert (await complete_capture_job(conn,storage,jid,body))["outcome"] == "no_animal"
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1",cid) == 0
    other = result()
    _,cid2,jid2,storage2 = await seed(conn,other)
    await fail_capture_job(conn,jid2,Failure(lease_token=other.lease_token,error="decode failed",retryable=False))
    assert await conn.fetchval("SELECT processing_state FROM captures WHERE id=$1",cid2) == "failed"
    with pytest.raises(HTTPException):
        await complete_capture_job(conn,storage2,jid2,other)


@pytest.mark.parametrize("second_species", ["dog", "cat"])
async def test_db_shared_reports_and_species_matching(migrated_db, second_species):
    from app.routes.moderation import report_sighting, review_sighting
    from app.matching import ensure_compatible_observations, find_candidates
    import numpy as np
    conn = migrated_db
    body = result()
    body.instances[1].species = second_species
    oid,cid,jid,storage = await seed(conn,body)
    await complete_capture_job(conn,storage,jid,body)
    ids = [r["id"] for r in await conn.fetch("SELECT id FROM sightings WHERE capture_id=$1 ORDER BY id",cid)]
    with pytest.raises(HTTPException):
        await ensure_compatible_observations(conn,ids)
    assert not await find_candidates(conn,np.asarray(body.instances[0].vector),lat=None,lng=None,
        radius_m=1000,exclude_sighting_id=ids[0])
    second = uuid4()
    await conn.execute("INSERT INTO observers(id) VALUES($1)",second)
    assert not (await report_sighting(ids[0],"offensive",None,oid,conn))["hidden"]
    assert (await report_sighting(ids[1],"offensive",None,second,conn))["hidden"]
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1 AND review_status='pending'",cid) == 2
    await review_sighting(ids[0], "rejected", reason="Shared capture reviewed",
                          action=None, moderator_id=oid, conn=conn)
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1 AND review_status='rejected'",cid) == 2


async def test_db_upload_gate_and_cross_endpoint_idempotency(migrated_db,monkeypatch):
    from fastapi import UploadFile
    from app.routes.capture import create_capture
    from tests.test_media_jobs import FakePool
    conn = migrated_db
    oid = uuid4()
    await conn.execute("INSERT INTO observers(id) VALUES($1)",oid)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=FakePool(conn))))
    storage = SimpleNamespace(put=AsyncMock())
    kwargs = dict(request=request,photos=None,video=UploadFile(io.BytesIO(b"video")),audio=None,lat=None,lng=None,
        geo_accuracy_m=None,client_token="capture-token",geo_source="none",captured_at=datetime.now(timezone.utc),
        reported_at=None,note="shared",observer_id=oid,storage=storage)
    monkeypatch.setattr(settings,"multi_animal_enabled",False)
    with pytest.raises(HTTPException) as exc:
        await create_capture(**kwargs)
    assert exc.value.status_code == 404
    monkeypatch.setattr(settings,"multi_animal_enabled",True)
    monkeypatch.setattr(settings,"media_jobs_enabled",True)
    received = await create_capture(**kwargs)
    assert received["processing_state"] == "queued" and not received["sighting_ids"]
    monkeypatch.setattr(settings,"multi_animal_enabled",False)
    assert (await create_capture(**kwargs))["duplicate"]
    legacy = uuid4()
    await conn.execute("INSERT INTO sightings(id,observer_id,client_token,captured_at) VALUES($1,$2,'legacy-token',now())",legacy,oid)
    kwargs["client_token"] = "legacy-token"
    replay = await create_capture(**kwargs)
    assert replay["capture_id"] == legacy and replay["sighting_ids"] == [legacy]


def tracked(*frames, same_look=False, new_worker=True):
    """Run the real tracking policy and shape its result as a worker completion would.

    The n-th animal of every frame is the same individual, with its own look
    (a shared direction plus a little per-view noise); `same_look` gives every
    animal one look, as look-alike siblings would have.
    """
    import numpy as np
    from app.detect_reid import AnimalDetection
    from app.tracking import SamplingCoverage, associate_frames, make_frame
    built, view = [], 0
    for ordinal, species in enumerate(frames):
        evidence = []
        for n, name in enumerate(species):
            vector = np.zeros(2152)
            vector[0 if same_look else n] = 1.0
            vector[100 + view] = 0.3
            view += 1
            vector /= np.linalg.norm(vector)
            evidence.append((AnimalDetection(detection_index=n, species=name, confidence=0.9,
                raw_box=(20*n+1, 1, 20*n+9, 9), crop_box=(20*n, 0, 20*n+10, 10)), vector, None))
        built.append(make_frame(f"photo:{ordinal}", ordinal, None, 100, 80, 0.9, 0, evidence))
    analysis = associate_frames(tuple(built), SamplingCoverage("photos", len(built), len(built),
        None, None, None, 12, 12, True))
    tracks = {iid: t.track_id for t in analysis.tracks for iid in t.instance_ids}
    sources = [SourceFrame(photo_id=uuid4(), width=100, height=80, phash="0123456789abcdef",
        dog_confidence=0.9, cat_confidence=0.0) for _ in built]
    observed = [(f, i) for f in built for i in f.instances]
    instances = [{"index": index, "source_photo_id": sources[f.frame_index].photo_id,
        "track_id": tracks[i.instance_id], "species": i.detection.species, "confidence": 0.9,
        "bbox": tuple(int(v) for v in i.detection.raw_box), "crop_bbox": i.detection.crop_box,
        "width": 10, "height": 10, "phash": "0123456789abcdef", "vector": i.vector.tolist()}
        for index, (f, i) in enumerate(observed)]
    index_of = {i.instance_id: index for index, (_, i) in enumerate(observed)}
    extra = {}
    if not new_worker:
        # An older worker never mixed labels in a track; keep each box its own.
        for item in instances:
            item["track_id"] = f"old:{item['index']}"
    if new_worker:
        extra = dict(grouping_policy=analysis.tracking_policy, tracks=[dict(track_id=t.track_id,
            species=t.species, species_uncertain=t.species_uncertain, species_share=t.species_share,
            confidence=t.confidence, confident=t.confident, reasons=list(t.reasons),
            representative_index=index_of[t.representative_instance_id]) for t in analysis.tracks])
    return MultiCompletion(lease_token="x"*43, pipeline_version=MULTI_PIPELINE_VERSION,
        model="miewid-msv3", frames=sources, instances=instances, needs_review=analysis.requires_review,
        **extra)


async def test_db_single_dog_burst_publishes_one_animal_with_mean_vector(migrated_db):
    import json
    import numpy as np
    conn = migrated_db
    body = tracked(("dog",), ("dog",), ("dog",))
    oid,cid,jid,storage = await seed(conn,body)
    assert (await complete_capture_job(conn,storage,jid,body))["outcome"] == "ready"
    (child,) = await conn.fetch("SELECT id,species,vec_miew::text AS vec,cover_photo_id FROM sightings WHERE capture_id=$1",cid)
    assert child["species"] == "dog"
    # The sighting's probe is the normalised mean of every view, not the first.
    vec = np.asarray([float(v) for v in child["vec"].strip("[]").split(",")])
    views = np.array([np.asarray(i.vector) for i in body.instances])
    mean = views.mean(axis=0)
    np.testing.assert_allclose(vec, mean / np.linalg.norm(mean), atol=1e-5)
    assert child["cover_photo_id"] is not None
    assert await conn.fetchval("SELECT count(*) FROM animal_instances WHERE sighting_id=$1",child["id"]) == 3
    # resolve_sighting counts frames from embedded photos on the sighting, so
    # the burst is no longer judged thin evidence one view at a time.
    assert await conn.fetchval("""SELECT count(*) FROM photos p JOIN embeddings e ON e.photo_id=p.id
        WHERE p.sighting_id=$1""",child["id"]) == 3
    groups = json.loads(await conn.fetchval("SELECT review_groups FROM captures WHERE id=$1",cid))
    assert [len(g["instance_ids"]) for g in groups] == [3]
    assert groups[0]["species"] == "dog"


async def test_db_dog_and_cat_together_publish_two_animals(migrated_db):
    conn = migrated_db
    body = tracked(("dog","cat"), ("dog","cat"))
    oid,cid,jid,storage = await seed(conn,body)
    assert (await complete_capture_job(conn,storage,jid,body))["outcome"] == "ready"
    rows = await conn.fetch("""SELECT s.species,count(a.id) AS views FROM sightings s
        JOIN animal_instances a ON a.sighting_id=s.id WHERE s.capture_id=$1 GROUP BY s.id,s.species""",cid)
    assert sorted((r["species"],r["views"]) for r in rows) == [("cat",2),("dog",2)]


async def test_db_two_distinct_dogs_that_reappear_publish_on_their_own(migrated_db):
    # Akash, 2026-11-19: a confident grouping no longer waits for a person.
    conn = migrated_db
    body = tracked(("dog","dog"), ("dog",))
    assert not body.needs_review
    oid,cid,jid,storage = await seed(conn,body)
    assert (await complete_capture_job(conn,storage,jid,body))["outcome"] == "ready"
    rows = await conn.fetch("""SELECT count(a.id) AS views FROM sightings s
        JOIN animal_instances a ON a.sighting_id=s.id WHERE s.capture_id=$1 GROUP BY s.id""",cid)
    assert sorted(r["views"] for r in rows) == [1,2]


async def test_db_look_alike_dogs_wait_with_the_best_grouping_filled_in(migrated_db):
    from app.routes.capture import get_capture
    conn = migrated_db
    body = tracked(("dog","dog"), ("dog",), same_look=True)
    oid,cid,jid,storage = await seed(conn,body)
    assert (await complete_capture_job(conn,storage,jid,body))["outcome"] == "needs_review"
    assert await conn.fetchval("SELECT count(*) FROM sightings WHERE capture_id=$1",cid) == 0
    status = await get_capture(cid,oid,conn,storage)
    assert status.processing_state == "needs_review"
    assert sorted(len(g.instance_ids) for g in status.groups) == [1,2]
    assert [h.instance_ids for h in status.animal_hints] == [g.instance_ids for g in status.groups]
    unsure = [h for h in status.animal_hints if len(h.instance_ids) == 2]
    assert unsure[0].confident is False and "close_alternative" in unsure[0].reasons
    assert all(g.species == "dog" for g in status.groups)


async def test_db_worker_says_ready_but_an_unsure_track_still_holds(migrated_db):
    conn = migrated_db
    body = tracked(("dog",), ("dog",))
    tracks = [t.model_copy(update={"species_uncertain": True}) for t in body.tracks]
    body = body.model_copy(update={"tracks": tracks})
    oid,cid,jid,storage = await seed(conn,body)
    assert (await complete_capture_job(conn,storage,jid,body))["outcome"] == "needs_review"


async def test_db_old_worker_without_tracks_keeps_the_old_meaning(migrated_db):
    from app.routes.capture import get_capture
    conn = migrated_db
    body = tracked(("dog","dog"), ("dog",), new_worker=False)
    body = body.model_copy(update={"needs_review": True})
    assert body.tracks is None
    oid,cid,jid,storage = await seed(conn,body)
    assert (await complete_capture_job(conn,storage,jid,body))["outcome"] == "needs_review"
    status = await get_capture(cid,oid,conn,storage)
    assert len(status.animal_hints) == len(status.groups)
    assert all(h.confidence is None for h in status.animal_hints)
    assert not await conn.fetchval("SELECT count(*) FROM capture_tracks WHERE capture_id=$1",cid)



async def test_every_upload_has_its_own_preview_before_any_animal_is_found(migrated_db):
    """A queued, no-animal or failed upload showed "No preview yet" in the
    Journal: its picture came only from detected animal boxes."""
    from app.routes.capture import get_capture
    conn = migrated_db
    body = result(count=0)
    oid,cid,jid,storage = await seed(conn,body)
    # Not yet read: the source photo is all there is, and it is enough.
    status = await get_capture(cid,oid,conn,storage)
    assert not status.instances
    source = body.frames[0].photo_id
    assert status.preview_thumb_url == f"signed:source/{source}_thumb.webp"
    await complete_capture_job(conn,storage,jid,body)
    status = await get_capture(cid,oid,conn,storage)
    assert status.processing_state == "no_animal" and not status.instances
    assert status.preview_thumb_url == f"signed:source/{source}_thumb.webp"
    # Someone else's upload is no preview of yours.
    with pytest.raises(HTTPException):
        await get_capture(cid,uuid4(),conn,storage)


async def test_a_capture_with_no_photo_yet_has_no_preview(migrated_db):
    """A clip is not a photo until its frames are read; nothing to show, nothing invented."""
    from app.routes.capture import get_capture
    conn = migrated_db
    oid,cid,jid,storage = await seed(conn,result(count=0),kind="video")
    assert (await get_capture(cid,oid,conn,storage)).preview_thumb_url is None
