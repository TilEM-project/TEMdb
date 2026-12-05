from unittest.mock import AsyncMock

import httpx
import pytest

from temdb.client import TEMdbClient
from temdb.client.exceptions import TEMdbConflictError
from temdb.client.resources.acquisition import AcquisitionResource
from temdb.client.resources.roi import ROIResource
from temdb.models import TileUpdate

API = "http://test/api/v2"


def _tile(raster_index: int) -> dict:
    return {
        "tile_id": f"M_r000_c{raster_index:03d}",
        "acquisition_id": "ACQ1",
        "raster_index": raster_index,
        "stage_position": {"x": 0.0, "y": 0.0},
        "raster_position": {"row": 0, "col": raster_index},
        "retake": 0,
        "focus_score": 0.9,
        "min_value": 0,
        "max_value": 255,
        "mean_value": 128,
        "std_value": 25,
        "image": {
            "protocol": "s3",
            "server": "http://localhost:9000",
            "bucket": "tiles",
            "key": "p.tif",
        },
    }


@pytest.mark.asyncio
async def test_get_tiles_posts_tile_ids():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = {"items": [], "next_cursor": None, "total": 0}

    tile_ids = ["M_r000_c001"]
    await res.get_tiles("ACQ1", x_min=1.0, x_max=2.0, y_min=3.0, y_max=4.0, tile_ids=tile_ids, limit=10)

    assert request.await_args.args[0] == "POST"
    assert request.await_args.args[1] == "acquisitions/ACQ1/tiles/filtered"
    assert request.await_args.kwargs["params"] == {
        "limit": 10,
        "x_min": 1.0,
        "x_max": 2.0,
        "y_min": 3.0,
        "y_max": 4.0,
    }
    assert request.await_args.kwargs["json"] == tile_ids


@pytest.mark.asyncio
async def test_get_all_tiles_sends_bounds_and_tile_ids():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.side_effect = [
        {"items": [_tile(0)], "next_cursor": "c1", "total": 2},
        {"items": [_tile(1)], "next_cursor": None, "total": 2},
    ]

    tile_ids = ["M_r000_c000", "M_r000_c001"]
    await res.get_all_tiles("ACQ1", page_limit=1, x_min=10.0, x_max=20.0, tile_ids=tile_ids)

    first_call = request.await_args_list[0]
    second_call = request.await_args_list[1]
    assert first_call.kwargs["params"]["x_min"] == 10.0
    assert first_call.kwargs["params"]["x_max"] == 20.0
    assert second_call.kwargs["params"]["x_min"] == 10.0
    assert second_call.kwargs["params"]["x_max"] == 20.0
    assert first_call.kwargs["json"] == tile_ids
    assert second_call.kwargs["json"] == tile_ids


@pytest.mark.asyncio
async def test_get_all_tiles_rejects_unknown_keyword():
    request = AsyncMock()
    res = AcquisitionResource(request, API)

    with pytest.raises(TypeError):
        await res.get_all_tiles("ACQ1", xmin=10.0)

    request.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_all_tiles_returns_requested_fields():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = {"items": [{"tile_id": "M_r000_c000"}], "next_cursor": None, "total": 1}

    tiles = await res.get_all_tiles("ACQ1", fields=["tile_id"])

    assert request.await_args.kwargs["params"]["fields"] == ["tile_id"]
    assert tiles == [{"tile_id": "M_r000_c000"}]


@pytest.mark.asyncio
async def test_get_tiles_without_tile_ids_uses_get():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = {"items": [], "next_cursor": None, "total": 0}

    await res.get_tiles("ACQ1", x_min=1.0, limit=10)

    assert request.await_args.args[:2] == ("GET", "acquisitions/ACQ1/tiles")
    assert "json" not in request.await_args.kwargs


@pytest.mark.asyncio
async def test_get_tiles_posts_empty_tile_ids():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = {"items": [], "next_cursor": None, "total": 0}

    assert await res.get_tiles("ACQ1", tile_ids=[]) == []

    assert request.await_args.args[:2] == ("POST", "acquisitions/ACQ1/tiles/filtered")
    assert request.await_args.kwargs["json"] == []


@pytest.mark.asyncio
async def test_roi_list_acquisitions_filters_by_roi_and_status():
    request = AsyncMock()
    res = ROIResource(request, API)
    request.return_value = {
        "items": [
            {
                "id": 1,
                "acquisition_id": "ACQ1",
                "montage_id": "M",
                "specimen_id": "S",
                "roi_id": "R",
                "acquisition_task_id": "T",
                "run_id": "0190a6b2-7c3e-7000-8000-000000000001",
                "microscope_id": "0190a6b2-7c3e-7000-8000-000000000002",
                "kind": "montage",
                "hardware_settings": {
                    "camera_model": "FalconIV",
                    "camera_serial": "SN001",
                    "camera_bit_depth": 16,
                    "media_type": "carbon-film",
                },
                "acquisition_settings": {
                    "magnification": 10000,
                    "spot_size": 3,
                    "exposure_time": 100,
                    "tile_size": [4096, 4096],
                    "tile_overlap": 0.1,
                    "saved_bit_depth": 8,
                },
                # old qc-passed maps to status=complete + qc_state=qc_pass
                "status": "complete",
                "qc_state": "qc_pass",
                "transfer_state": "not_started",
                "start_time": "2026-06-09T00:00:00Z",
                "end_time": "2026-06-09T01:00:00Z",
            }
        ],
        "next_cursor": None,
        "total": 1,
    }
    out = await res.list_acquisitions("R", status="complete")
    assert request.await_args.args[1] == "acquisitions"
    assert request.await_args.kwargs["params"]["roi_id"] == "R"
    assert request.await_args.kwargs["params"]["status"] == "complete"
    assert out[0].acquisition_id == "ACQ1"
    assert out[0].qc_state == "qc_pass"


@pytest.mark.asyncio
async def test_roi_list_acquisitions_follows_every_cursor_with_the_filters():
    request = AsyncMock(
        side_effect=[
            {"items": [], "next_cursor": "c2", "total": 0},
            {"items": [], "next_cursor": None, "total": 0},
        ]
    )
    res = ROIResource(request, API)
    out = await res.list_acquisitions("R", status="in_flight", qc_state="needs_review")
    sent = [call.kwargs["params"] for call in request.await_args_list]
    assert [params.get("cursor") for params in sent] == [None, "c2"]
    assert all(params["roi_id"] == "R" for params in sent)
    assert all(params["status"] == "in_flight" and params["qc_state"] == "needs_review" for params in sent)
    assert out == []


@pytest.mark.asyncio
async def test_acquisition_list_passes_status_and_qc_state():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = {"items": [], "next_cursor": None, "total": 0}
    await res.list(status="in_flight", qc_state="pending")
    assert request.await_args.args[1] == "acquisitions"
    params = request.await_args.kwargs["params"]
    assert params["status"] == "in_flight"
    assert params["qc_state"] == "pending"


@pytest.mark.asyncio
async def test_acquisition_list_with_full_metadata_passes_status():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = {"items": [], "next_cursor": None, "total": 0}
    await res.list_with_full_metadata(status="failed")
    params = request.await_args.kwargs["params"]
    assert params["status"] == "failed"


@pytest.mark.asyncio
async def test_update_tile_sends_patch_and_returns_model():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = _tile(7)

    out = await res.update_tile("ACQ1", "018f-7", TileUpdate(focus_score=0.95))

    method, endpoint = request.await_args.args[0], request.await_args.args[1]
    assert (method, endpoint) == ("PATCH", "acquisitions/ACQ1/tiles/018f-7")
    assert request.await_args.kwargs["json"] == {"focus_score": 0.95}
    assert out.tile_id == "M_r000_c007"
    assert out.focus_score == 0.9


@pytest.mark.asyncio
async def test_update_tiles_bulk_sends_patch_and_returns_models():
    request = AsyncMock()
    res = AcquisitionResource(request, API)
    request.return_value = [_tile(0), _tile(1)]

    out = await res.update_tiles_bulk(
        "ACQ1",
        {
            "018f-0": TileUpdate(focus_score=0.91),
            "018f-1": TileUpdate(stage_position={"x": 10.0, "y": 20.0}),
        },
    )

    method, endpoint = request.await_args.args[0], request.await_args.args[1]
    assert (method, endpoint) == ("PATCH", "acquisitions/ACQ1/tiles/bulk")
    assert request.await_args.kwargs["json"] == {
        "018f-0": {"focus_score": 0.91},
        "018f-1": {"stage_position": {"x": 10.0, "y": 20.0}},
    }
    assert [tile.tile_id for tile in out] == ["M_r000_c000", "M_r000_c001"]


@pytest.mark.asyncio
async def test_delete_all_tiles_on_a_complete_acquisition_raises_conflict():
    client = TEMdbClient("https://api.temdb.example.com")
    req = httpx.Request("DELETE", "https://api.temdb.example.com/api/v2/acquisitions/ACQ1/tiles/all")
    client._http_client.request = AsyncMock(
        return_value=httpx.Response(409, request=req, json={"detail": "Acquisition 'ACQ1' is complete"})
    )
    try:
        with pytest.raises(TEMdbConflictError, match="is complete"):
            await client.acquisition.delete_all_tiles("ACQ1")
    finally:
        await client.close()
