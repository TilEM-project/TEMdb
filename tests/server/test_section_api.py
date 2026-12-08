import asyncio
import base64
import hashlib
import io
from contextlib import closing
from datetime import datetime, timezone

import boto3
import httpx
import pytest
from httpx import AsyncClient
from minio.error import S3Error
from sqlalchemy import select

from temdb.models import SectionQuality
from temdb.server.api.v2.section import mark_apertures_used
from temdb.server.sqlmodels import ROISQLModel, SectionSQLModel, SubstrateSQLModel


@pytest.mark.asyncio
async def test_list_sections_unfiltered(async_client: AsyncClient):
    """Test retrieving a list of all sections."""
    response = await async_client.get("/api/v2/sections")
    assert response.status_code == 200
    assert isinstance(response.json()["items"], list)


@pytest.mark.asyncio
async def test_list_sections_filtered(
    async_client: AsyncClient,
    test_specimen,
    test_block,
    test_cutting_session,
    test_section,
):
    """Test filtering sections by various criteria."""
    response_spec = await async_client.get(f"/api/v2/sections?specimen_id={test_specimen.specimen_id}")
    assert response_spec.status_code == 200
    assert all(s["specimen_id"] == test_specimen.specimen_id for s in response_spec.json()["items"])
    assert any(s["section_id"] == test_section.section_id for s in response_spec.json()["items"])

    response_block = await async_client.get(f"/api/v2/sections?block_id={test_block.block_id}")
    assert response_block.status_code == 200
    assert all(s["block_id"] == test_block.block_id for s in response_block.json()["items"])
    assert any(s["section_id"] == test_section.section_id for s in response_block.json()["items"])

    response_session = await async_client.get(
        f"/api/v2/sections?cutting_session_id={test_cutting_session.cutting_session_id}"
    )
    assert response_session.status_code == 200
    assert all(
        s["cutting_session_id"] == test_cutting_session.cutting_session_id for s in response_session.json()["items"]
    )
    assert any(s["section_id"] == test_section.section_id for s in response_session.json()["items"])

    response_media = await async_client.get(f"/api/v2/sections?media_id={test_section.media_id}")
    assert response_media.status_code == 200
    assert all(s["media_id"] == test_section.media_id for s in response_media.json()["items"])
    assert any(s["section_id"] == test_section.section_id for s in response_media.json()["items"])


@pytest.mark.asyncio
async def test_create_section(async_client: AsyncClient, test_cutting_session, test_layout):
    """Test creating a new section."""

    substrate_id_hr = f"TEST_SUB_CREATE_{int(datetime.now(timezone.utc).timestamp())}"
    substrate_data = {
        "media_id": substrate_id_hr,
        "substrate_layout_id": test_layout.layout_id,
    }

    response = await async_client.post("/api/v2/substrates", json=substrate_data)
    assert response.status_code == 201
    response_data = response.json()
    assert response_data["media_id"] == substrate_id_hr

    section_id_hr = f"{substrate_id_hr}_S1"
    section_data = {
        "cutting_session_id": test_cutting_session.cutting_session_id,
        "timestamp": "2026-09-04T16:00:00+00:00",
        "media_id": substrate_id_hr,
        "aperture_index": 0,
        "optical_images": {
            "post_dropoff_image": {
                "protocol": "s3",
                "server": "http://localhost:9000",
                "bucket": "images",
                "key": "http://example.com/image.png",
            }
        },
        "run_parameters": {"cutting_thickness_um": 45.5, "water_added": True},
    }
    response = await async_client.post("/api/v2/sections", json=section_data)
    assert response.status_code == 201
    response_data = response.json()
    assert response_data["section_id"] == section_id_hr
    assert response_data["cutting_session_id"] == test_cutting_session.cutting_session_id
    assert response_data["block_id"] == test_cutting_session.block_id
    assert response_data["specimen_id"] == test_cutting_session.specimen_id
    assert response_data["section_number"] == 1
    assert response_data["run_parameters"]["cutting_thickness_um"] == 45.5
    assert response_data["run_parameters"]["water_added"] is True


@pytest.mark.asyncio
async def test_create_sections_batch(async_client: AsyncClient, test_cutting_session, test_layout):
    """Test creating multiple sections in a batch request."""
    timestamp = int(datetime.now(timezone.utc).timestamp())
    media_base = f"TEST_SUB_BATCH_{timestamp}"

    substrates_data = []
    for i in range(2):
        substrate_id = f"{media_base}_{i}"
        substrates_data.append(
            {
                "media_id": substrate_id,
                "substrate_layout_id": test_layout.layout_id,
            }
        )

    for substrate_data in substrates_data:
        substrate_response = await async_client.post("/api/v2/substrates", json=substrate_data)
        assert substrate_response.status_code == 201

    sections_data = []
    for i in range(5):
        substrate_idx = i % 2
        sections_data.append(
            {
                "cutting_session_id": test_cutting_session.cutting_session_id,
                "timestamp": f"2026-09-04T16:0{i}:00+00:00",
                "media_id": f"{media_base}_{substrate_idx}",
                "aperture_index": i % 3,
                "optical_images": {
                    "post_dropoff_image": {
                        "protocol": "s3",
                        "server": "http://localhost:9000",
                        "bucket": "images",
                        "key": f"http://example.com/image_{i}.png",
                    }
                },
            }
        )

    response = await async_client.post("/api/v2/sections/batch", json=sections_data)

    assert response.status_code == 201
    created_sections = response.json()
    assert len(created_sections) == 5

    for i, section in enumerate(created_sections):
        substrate_idx = i % 2
        section_number = i // 2 + 1
        expected_section_id = f"{media_base}_{substrate_idx}_S{section_number}"

        assert section["section_id"] == expected_section_id
        assert section["cutting_session_id"] == test_cutting_session.cutting_session_id
        assert section["specimen_id"] == test_cutting_session.specimen_id
        assert section["block_id"] == test_cutting_session.block_id
        assert section["section_number"] == section_number
        assert section["media_id"] == f"{media_base}_{substrate_idx}"

        get_path = f"/api/v2/sections/{expected_section_id}"
        get_response = await async_client.get(get_path)
        assert get_response.status_code == 200

    for i, section in enumerate(created_sections):
        delete_path = f"/api/v2/sections/{section['section_id']}"
        await async_client.delete(delete_path)


@pytest.mark.asyncio
async def test_create_sections_batch_empty(async_client: AsyncClient):
    """Test creating an empty batch of sections returns 400."""
    response = await async_client.post("/api/v2/sections/batch", json=[])
    assert response.status_code == 400
    assert "cannot be empty" in response.json()["detail"]


@pytest.mark.asyncio
async def test_create_sections_batch_invalid_session(async_client: AsyncClient, test_substrate):
    """Test creating sections with an invalid cutting session ID."""
    sections_data = [
        {
            "cutting_session_id": "NON_EXISTENT_SESSION_ID",
            "timestamp": "2026-09-04T16:00:00+00:00",
            "media_id": test_substrate.media_id,
            "aperture_index": 0,
            "optical_images": {
                "post_dropoff_image": {
                    "protocol": "s3",
                    "server": "http://localhost:9000",
                    "bucket": "images",
                    "key": "http://foobar.com/image.png",
                }
            },
        }
    ]

    response = await async_client.post("/api/v2/sections/batch", json=sections_data)
    assert response.status_code == 404
    assert response.json()["error_code"] == "MISSING_PARENT"
    assert response.json()["context"] == {"parent": "cutting session", "id": "NON_EXISTENT_SESSION_ID"}


@pytest.mark.asyncio
async def test_create_sections_batch_invalid_substrate(async_client: AsyncClient, test_cutting_session):
    """Test creating sections with an invalid substrate/media ID."""
    sections_data = [
        {
            "cutting_session_id": test_cutting_session.cutting_session_id,
            "timestamp": "2026-09-04T16:00:00+00:00",
            "media_id": "NON_EXISTENT_MEDIA_ID",
            "aperture_index": 0,
            "optical_images": {
                "post_dropoff_image": {
                    "protocol": "s3",
                    "server": "http://localhost:9000",
                    "bucket": "images",
                    "key": "http://example.com/image.png",
                }
            },
        }
    ]

    response = await async_client.post("/api/v2/sections/batch", json=sections_data)
    assert response.status_code == 404
    assert response.json()["error_code"] == "MISSING_PARENT"
    assert response.json()["context"] == {"parent": "substrate", "id": "NON_EXISTENT_MEDIA_ID"}


@pytest.mark.asyncio
async def test_unknown_substrate_is_404(async_client: AsyncClient, test_cutting_session):
    section_data = {
        "cutting_session_id": test_cutting_session.cutting_session_id,
        "timestamp": "2026-09-04T16:00:00+00:00",
        "media_id": "NON_EXISTENT_MEDIA_ID",
        "aperture_index": 0,
    }

    response = await async_client.post("/api/v2/sections", json=section_data)
    assert response.status_code == 404
    assert response.json()["error_code"] == "MISSING_PARENT"
    assert response.json()["context"] == {"parent": "substrate", "id": "NON_EXISTENT_MEDIA_ID"}


@pytest.mark.asyncio
async def test_create_sections_batch_duplicate_placements(async_client: AsyncClient, test_cutting_session, test_layout):
    timestamp = int(datetime.now(timezone.utc).timestamp())
    media_id = f"TEST_SUB_DUP_{timestamp}"

    substrate_data = {
        "media_id": media_id,
        "substrate_layout_id": test_layout.layout_id,
    }

    substrate_response = await async_client.post("/api/v2/substrates", json=substrate_data)
    assert substrate_response.status_code == 201

    sections_data = [
        {
            "cutting_session_id": test_cutting_session.cutting_session_id,
            "timestamp": "2026-09-04T16:00:00+00:00",
            "media_id": media_id,
            "aperture_index": 0,
            "optical_images": {
                "post_dropoff_image": {
                    "protocol": "s3",
                    "server": "http://localhost:9000",
                    "bucket": "images",
                    "key": "http://image.server.com/image1.png",
                }
            },
        },
        {
            "cutting_session_id": test_cutting_session.cutting_session_id,
            "timestamp": "2026-09-04T16:00:00+00:00",
            "media_id": media_id,
            "aperture_index": 0,
            "optical_images": {
                "post_dropoff_image": {
                    "protocol": "s3",
                    "server": "http://localhost:9000",
                    "bucket": "images",
                    "key": "http://some.other.place.com/image2.png",
                }
            },
        },
    ]

    response = await async_client.post("/api/v2/sections/batch", json=sections_data)
    assert response.status_code == 422
    assert "more than once" in response.json()["detail"]


@pytest.mark.asyncio
async def test_get_section(async_client: AsyncClient, test_cutting_session, test_section):
    """Test retrieving a specific section by human-readable IDs."""
    path = f"/api/v2/sections/{test_section.section_id}"
    response = await async_client.get(path)
    assert response.status_code == 200
    response_data = response.json()
    assert response_data["section_id"] == test_section.section_id
    assert response_data["cutting_session_id"] == test_cutting_session.cutting_session_id
    assert response_data["id"] == test_section.id


@pytest.mark.asyncio
async def test_get_section_not_found(async_client: AsyncClient, test_cutting_session):
    """Test retrieving a non-existent section."""
    path = "/api/v2/sections/NON_EXISTENT_SECTION"
    response = await async_client.get(path)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_update_section(async_client: AsyncClient, test_cutting_session, test_section):
    """Test updating a section's quality."""
    update_data = {
        "section_metrics": {"quality": SectionQuality.BROKEN},
        "run_parameters": {"cut_cycle": 0.6},
        "optical_images": {
            "post_dropoff_image": {
                "protocol": "s3",
                "server": "http://localhost:9000",
                "bucket": "images",
                "key": "/allen/something/something/profit.jpg",
            }
        },
    }
    path = f"/api/v2/sections/{test_section.section_id}"
    response = await async_client.patch(path, json=update_data)
    assert response.status_code == 200
    response_data = response.json()
    assert response_data["section_id"] == test_section.section_id
    assert response_data["section_metrics"]["quality"] == SectionQuality.BROKEN.value
    assert response_data["run_parameters"]["cut_cycle"] == 0.6


def section_image(key: str) -> dict[str, str]:
    return {"protocol": "s3", "server": "http://localhost:9000", "bucket": "images", "key": key}


async def test_section_patch_clears_one_image(async_client: AsyncClient, test_section):
    path = f"/api/v2/sections/{test_section.section_id}"
    images = {"qc_image": section_image("qc.png"), "post_dropoff_image": section_image("dropoff.png")}
    assert (await async_client.patch(path, json={"optical_images": images})).status_code == 200

    response = await async_client.patch(path, json={"optical_images": {"qc_image": None}})

    assert response.status_code == 200, response.text
    assert response.json()["optical_images"] == {
        "post_pickup_image": None,
        "post_dropoff_image": section_image("dropoff.png"),
        "qc_image": None,
    }


@pytest.mark.parametrize("cleared", [None, {"qc_image": None}])
async def test_section_patch_clears_all_images(async_client: AsyncClient, test_section, cleared):
    path = f"/api/v2/sections/{test_section.section_id}"
    assert (
        await async_client.patch(path, json={"optical_images": {"qc_image": section_image("qc.png")}})
    ).status_code == 200

    response = await async_client.patch(path, json={"optical_images": cleared})

    assert response.status_code == 200, response.text
    assert response.json()["optical_images"] is None


async def test_section_patch_changes_image(async_client: AsyncClient, test_section):
    path = f"/api/v2/sections/{test_section.section_id}"
    assert (
        await async_client.patch(path, json={"optical_images": {"qc_image": section_image("qc.png")}})
    ).status_code == 200

    response = await async_client.patch(path, json={"optical_images": {"qc_image": section_image("moved/qc.png")}})

    assert response.status_code == 200, response.text
    assert response.json()["optical_images"]["qc_image"] == section_image("moved/qc.png")


@pytest.mark.asyncio
async def test_delete_section(async_client: AsyncClient, test_cutting_session, test_substrate):
    """Test deleting a section successfully (when it has no dependencies like ROIs)."""
    section_data = {
        "cutting_session_id": test_cutting_session.cutting_session_id,
        "timestamp": "2026-09-04T16:00:00+00:00",
        "media_id": test_substrate.media_id,
        "aperture_index": 0,
    }

    create_response = await async_client.post("/api/v2/sections", json=section_data)
    assert create_response.status_code == 201
    section_id_hr = create_response.json()["section_id"]

    delete_path = f"/api/v2/sections/{section_id_hr}"
    delete_response = await async_client.delete(delete_path)
    assert delete_response.status_code == 204

    get_response = await async_client.get(delete_path)
    assert get_response.status_code == 404


@pytest.mark.asyncio
async def test_delete_section_with_rois(async_client: AsyncClient, test_section, test_roi):
    """Test that deleting a section fails if it has associated ROIs."""
    path = f"/api/v2/sections/{test_section.section_id}"
    response = await async_client.delete(path)
    assert response.status_code == 409
    response_data = response.json()
    assert response_data["error_code"] == "FOREIGN_KEY_VIOLATION"
    assert response_data["context"]["table"] == ROISQLModel.__tablename__


async def test_delete_section_with_image_is_409(async_client: AsyncClient, test_db_manager, test_section):
    async with test_db_manager.async_session_factory() as session:
        section = await session.get(SectionSQLModel, test_section.id)
        section.optical_images = {
            "post_dropoff_image": {"protocol": "s3", "server": "http://m", "bucket": "images", "key": "a.tif"}
        }
        await session.commit()

    response = await async_client.delete(f"/api/v2/sections/{test_section.section_id}")

    assert response.status_code == 409, response.text
    assert "image" in response.json()["detail"]
    assert (await async_client.get(f"/api/v2/sections/{test_section.section_id}")).status_code == 200


@pytest.mark.asyncio
async def test_list_cutting_session_sections(async_client: AsyncClient, test_cutting_session, test_section):
    """Test retrieving sections via the simplified session path."""
    path = f"/api/v2/sections/sessions/{test_cutting_session.cutting_session_id}"
    response = await async_client.get(path)
    assert response.status_code == 200
    response_data = response.json()["items"]
    assert isinstance(response_data, list)
    assert len(response_data) >= 1
    assert any(s["section_id"] == test_section.section_id for s in response_data)
    assert all(s["cutting_session_id"] == test_cutting_session.cutting_session_id for s in response_data)


@pytest.mark.asyncio
async def test_list_block_sections(async_client: AsyncClient, test_block, test_section):
    """Test retrieving sections via the simplified block path."""
    path = f"/api/v2/sections/blocks/{test_block.block_id}"
    response = await async_client.get(path)
    assert response.status_code == 200
    response_data = response.json()["items"]
    assert isinstance(response_data, list)
    assert len(response_data) >= 1
    assert any(s["section_id"] == test_section.section_id for s in response_data)
    assert all(s["block_id"] == test_block.block_id for s in response_data)


@pytest.mark.asyncio
async def test_list_specimen_sections(async_client: AsyncClient, test_specimen, test_section):
    """Test retrieving sections via the simplified specimen path."""
    path = f"/api/v2/sections/specimens/{test_specimen.specimen_id}"
    response = await async_client.get(path)
    assert response.status_code == 200
    response_data = response.json()["items"]
    assert isinstance(response_data, list)
    assert len(response_data) >= 1
    assert any(s["section_id"] == test_section.section_id for s in response_data)
    assert all(s["specimen_id"] == test_specimen.specimen_id for s in response_data)


@pytest.mark.asyncio
async def test_list_sections_by_media(async_client: AsyncClient, test_section):
    """Test retrieving sections by media ID."""
    path = f"/api/v2/sections/media/{test_section.media_id}"
    response = await async_client.get(path)
    assert response.status_code == 200
    response_data = response.json()["items"]
    assert isinstance(response_data, list)
    assert len(response_data) >= 1
    assert any(s["section_id"] == test_section.section_id for s in response_data)
    assert all(s["media_id"] == test_section.media_id for s in response_data)


# @pytest.mark.asyncio
# async def test_get_sections_by_barcode(async_client: AsyncClient, test_section):
#     """Test retrieving sections by barcode."""
#     if not test_section.barcode:
#         pytest.skip("Test section fixture does not have a barcode")
#     path = f"/api/v2/sections/barcode/{test_section.barcode}"
#     response = await async_client.get(path)
#     assert response.status_code == 200
#     response_data = response.json()
#     assert isinstance(response_data, list)
#     assert len(response_data) >= 1
#     assert any(s["section_id"] == test_section.section_id for s in response_data)
#     assert all(s["barcode"] == test_section.barcode for s in response_data)


@pytest.mark.asyncio
async def test_aperture_outside_layout_is_422(async_client: AsyncClient, test_cutting_session, test_substrate):
    section = {
        "cutting_session_id": test_cutting_session.cutting_session_id,
        "media_id": test_substrate.media_id,
        "timestamp": "2026-09-04T16:00:00+00:00",
        "aperture_index": 3,
    }
    assert (await async_client.post("/api/v2/sections", json=section)).status_code == 422
    assert (await async_client.post("/api/v2/sections/batch", json=[section])).status_code == 422


@pytest.mark.asyncio
async def test_move_outside_layout_is_422(async_client: AsyncClient, test_cutting_session, test_section):
    response = await async_client.patch(
        f"/api/v2/sections/{test_section.section_id}",
        json={"aperture_index": 3},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_blank_section_keeps_position(async_client: AsyncClient, test_cutting_session, test_substrate):
    response = await async_client.post(
        "/api/v2/sections",
        json={
            "cutting_session_id": test_cutting_session.cutting_session_id,
            "media_id": test_substrate.media_id,
            "timestamp": "2026-09-04T16:00:00+00:00",
            "position": {"x": 12.5, "y": -3.0},
        },
    )
    assert response.status_code == 201
    assert response.json()["aperture_index"] is None
    assert response.json()["position"] == {"x": 12.5, "y": -3.0}


@pytest.mark.asyncio
async def test_placement_marks_aperture_used(async_client: AsyncClient, test_cutting_session, test_layout):
    media_id = "TEST_SUB_MARKS_USED"
    created = await async_client.post(
        "/api/v2/substrates",
        json={
            "media_id": media_id,
            "substrate_layout_id": test_layout.layout_id,
            "aperture_status": ["available", "damaged", "available"],
        },
    )
    assert created.status_code == 201
    session_id = test_cutting_session.cutting_session_id

    for aperture in (0, 1):
        response = await async_client.post(
            "/api/v2/sections",
            json={
                "cutting_session_id": session_id,
                "timestamp": f"2026-09-04T16:0{aperture}:00+00:00",
                "media_id": media_id,
                "aperture_index": aperture,
            },
        )
        assert response.status_code == 201
    statuses = (await async_client.get(f"/api/v2/substrates/{media_id}")).json()["aperture_status"]
    assert statuses == ["used", "damaged", "available"]

    moved = await async_client.patch(f"/api/v2/sections/{media_id}_S1", json={"aperture_index": 2})
    assert moved.status_code == 200
    statuses = (await async_client.get(f"/api/v2/substrates/{media_id}")).json()["aperture_status"]
    assert statuses == ["used", "damaged", "used"]


@pytest.mark.asyncio
async def test_batch_marks_each_substrates_apertures_used(async_client: AsyncClient, test_cutting_session, test_layout):
    for media_id in ("TEST_SUB_BATCH_A", "TEST_SUB_BATCH_B"):
        body = {
            "media_id": media_id,
            "substrate_layout_id": test_layout.layout_id,
            "aperture_status": ["available", "damaged", "available"],
        }
        assert (await async_client.post("/api/v2/substrates", json=body)).status_code == 201
    session_id = test_cutting_session.cutting_session_id
    batch = [
        {
            "cutting_session_id": session_id,
            "timestamp": "2026-09-04T16:00:00+00:00",
            "media_id": "TEST_SUB_BATCH_A",
            "aperture_index": 0,
        },
        {
            "cutting_session_id": session_id,
            "timestamp": "2026-09-04T16:01:00+00:00",
            "media_id": "TEST_SUB_BATCH_A",
            "aperture_index": 1,
        },
        {
            "cutting_session_id": session_id,
            "timestamp": "2026-09-04T16:02:00+00:00",
            "media_id": "TEST_SUB_BATCH_B",
            "aperture_index": 2,
        },
        {"cutting_session_id": session_id, "timestamp": "2026-09-04T16:03:00+00:00", "media_id": "TEST_SUB_BATCH_B"},
    ]
    assert (await async_client.post("/api/v2/sections/batch", json=batch)).status_code == 201

    async def statuses(media_id: str) -> list[str]:
        return (await async_client.get(f"/api/v2/substrates/{media_id}")).json()["aperture_status"]

    assert await statuses("TEST_SUB_BATCH_A") == ["used", "damaged", "available"]
    assert await statuses("TEST_SUB_BATCH_B") == ["available", "damaged", "used"]


@pytest.mark.asyncio
async def test_list_sections_by_quality_pages_matches(async_client: AsyncClient, test_db_manager, test_section):
    """The quality filter applies before limit, so the page holds matching sections."""
    async with test_db_manager.async_session_factory() as session:
        broken = SectionSQLModel(
            section_id=f"{test_section.section_id}_BROKEN",
            section_number=test_section.section_number + 1,
            timestamp=test_section.timestamp,
            cutting_session_id=test_section.cutting_session_id,
            block_id=test_section.block_id,
            specimen_id=test_section.specimen_id,
            media_id=test_section.media_id,
            section_metrics={"quality": SectionQuality.BROKEN.value},
        )
        session.add(broken)
        await session.commit()

    response = await async_client.get("/api/v2/sections", params={"quality": SectionQuality.BROKEN.value, "limit": 1})
    assert [section["section_id"] for section in response.json()["items"]] == [broken.section_id]


@pytest.mark.asyncio
async def test_concurrent_creates_do_not_deadlock(test_db_manager, test_substrate):
    async with test_db_manager.async_session_factory() as inserting, test_db_manager.async_session_factory() as marking:
        try:
            await inserting.execute(
                select(SubstrateSQLModel.id)
                .where(SubstrateSQLModel.media_id == test_substrate.media_id)
                .with_for_update(read=True, key_share=True)
            )
            await asyncio.wait_for(mark_apertures_used(marking, test_substrate.media_id, [0]), timeout=5)
        finally:
            await inserting.rollback()
            await marking.rollback()


def _image_object(key: str) -> dict[str, str]:
    return {
        "protocol": "s3",
        "server": "http://s3.example.com",
        "bucket": "section-images",
        "key": key,
    }


@pytest.mark.asyncio
async def test_put_section_image_url_uploads_to_minio(
    async_client: AsyncClient,
    test_cutting_session,
    test_section,
    minio_s3,
):
    path = f"/api/v2/sections/{test_section.section_id}/images/post_dropoff_image"
    contents = b"image bytes written through the presigned URL"
    location = {
        "protocol": "s3",
        "server": minio_s3["server"],
        "bucket": minio_s3["bucket"],
        "key": f"/sections/{test_section.section_id}.png",
        "expiration": 900,
        "hash": base64.b64encode(hashlib.sha256(contents).digest()).decode("ascii"),
    }

    response = await async_client.post(path, json=location)

    assert response.status_code == 200, response.text
    presigned = response.json()
    assert presigned["protocol"] == "s3"
    assert presigned["bucket"] == minio_s3["bucket"]
    assert presigned["key"] == f"sections/{test_section.section_id}.png"
    assert presigned["expiration"] == 900

    async with httpx.AsyncClient() as s3_client:
        upload_response = await s3_client.put(
            presigned["url"], content=contents, headers={"x-amz-checksum-sha256": presigned["hash"]}
        )
    assert upload_response.status_code == 200

    uploaded = minio_s3["client"].get_object(
        minio_s3["bucket"],
        presigned["key"],
    )
    try:
        assert uploaded.read() == contents
    finally:
        uploaded.close()
        uploaded.release_conn()


@pytest.mark.asyncio
async def test_get_section_image_url_downloads_from_minio(
    async_client: AsyncClient,
    test_db_manager,
    test_cutting_session,
    test_section,
    minio_s3,
):
    key = f"sections/{test_section.section_id}.png"
    contents = b"image bytes retrieved through the presigned URL"
    with closing(boto3.client("s3", endpoint_url=minio_s3["server"])) as storage:
        storage.put_object(
            Bucket=minio_s3["bucket"],
            Key=key,
            Body=contents,
            ContentType="image/png",
            ChecksumSHA256=base64.b64encode(hashlib.sha256(contents).digest()).decode("ascii"),
        )
    image = {
        "protocol": "s3",
        "server": minio_s3["server"],
        "bucket": minio_s3["bucket"],
        "key": key,
    }
    async with test_db_manager.async_session_factory() as session:
        section = await session.scalar(
            select(SectionSQLModel).where(SectionSQLModel.section_id == test_section.section_id)
        )
        section.optical_images = {"post_dropoff_image": image}
        await session.commit()

    path = f"/api/v2/sections/{test_section.section_id}/images/post_dropoff_image"
    response = await async_client.get(path, params={"expiration": 600})

    assert response.status_code == 200, response.text
    presigned = response.json()
    assert presigned["protocol"] == "s3"
    assert presigned["bucket"] == minio_s3["bucket"]
    assert presigned["expiration"] == 600

    async with httpx.AsyncClient() as s3_client:
        download_response = await s3_client.get(presigned["url"])
    assert download_response.status_code == 200
    assert download_response.content == contents


@pytest.mark.parametrize("method", ["GET", "DELETE"])
@pytest.mark.parametrize("missing", ["section", "session", "image"])
async def test_section_image_missing_resource_returns_404(
    async_client, test_cutting_session, test_section, method, missing
):
    session_id = "MISSING_SESSION" if missing == "session" else test_cutting_session.cutting_session_id
    section_id = "MISSING_SECTION" if missing == "section" else test_section.section_id
    path = f"/api/v2/sections/sessions/{session_id}/sections/{section_id}/image"

    response = await async_client.request(method, path)

    assert response.status_code == 404, response.text


async def test_delete_section_image_removes_object_and_clears_metadata(
    async_client, test_db_manager, test_cutting_session, test_section, minio_s3
):
    image = {
        "protocol": "s3",
        "server": minio_s3["server"],
        "bucket": minio_s3["bucket"],
        "key": f"sections/{test_section.section_id}.png",
    }
    contents = b"section image"
    minio_s3["client"].put_object(image["bucket"], image["key"], io.BytesIO(contents), length=len(contents))
    async with test_db_manager.async_session_factory() as session:
        section = await session.scalar(select(SectionSQLModel).where(SectionSQLModel.id == test_section.id))
        section.optical_images = {"post_dropoff_image": image}
        await session.commit()
    path = f"/api/v2/sections/{test_section.section_id}/images/post_dropoff_image"

    response = await async_client.delete(path)

    assert response.status_code == 204, response.text
    assert response.content == b""
    with pytest.raises(S3Error) as error:
        minio_s3["client"].stat_object(image["bucket"], image["key"])
    assert error.value.code == "NoSuchKey"
    async with test_db_manager.async_session_factory() as session:
        section = await session.scalar(select(SectionSQLModel).where(SectionSQLModel.id == test_section.id))
        assert section is not None
        assert section.optical_images is None
    assert (await async_client.get(path)).status_code == 404
    assert (await async_client.delete(path)).status_code == 404
