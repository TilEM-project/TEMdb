import pytest
from pydantic import ValidationError

from temdb.models import (
    FileObject,
    Matcher,
    TileBase,
    TileCreate,
    TileFocusScore,
    TileResponse,
    TileUpdate,
)


def _tile_image(key: str) -> dict[str, str]:
    return {"protocol": "s3", "server": "http://localhost:9000", "bucket": "tiles", "key": key}


class TestMatcher:
    def test_valid_matcher(self):
        matcher = Matcher(
            row=0,
            col=1,
            dX=5.0,
            dY=3.0,
            dXsd=0.1,
            dYsd=0.1,
            distance=5.83,
            rotation=0.5,
            match_quality=0.95,
            position="top",
            pX=[100.0, 200.0],
            pY=[100.0, 200.0],
            qX=[105.0, 205.0],
            qY=[103.0, 203.0],
        )
        assert matcher.row == 0
        assert matcher.col == 1
        assert matcher.match_quality == 0.95

    def test_match_quality_is_optional(self):
        """A matcher without a match_quality, as HoloTEM produces, validates with it unset."""
        matcher = Matcher(
            row=0,
            col=1,
            dX=5.0,
            dY=3.0,
            dXsd=0.1,
            dYsd=0.1,
            distance=5.83,
            rotation=0.5,
            position="top",
            pX=[100.0],
            pY=[100.0],
            qX=[105.0],
            qY=[103.0],
        )
        assert matcher.match_quality is None


class TestTileCreate:
    def test_valid_tile_create(self):
        tile = TileCreate(
            raster_index=0,
            stage_position={"x": 100.0, "y": 200.0},
            raster_position={"row": 0, "col": 0},
            focus_score=0.95,
            min_value=0.0,
            max_value=255.0,
            mean_value=128.0,
            std_value=25.0,
            image=_tile_image("TILE_001.tif"),
        )
        assert tile.retake == 0
        assert tile.raster_index == 0
        assert tile.focus_score == 0.95

    def test_tile_create_missing_required_field(self):
        with pytest.raises(ValidationError):
            TileCreate(raster_index=0)

    def test_tile_create_rejects_a_tile_id(self):
        """A tile's name is derived from its position by the server, so create takes no tile_id."""
        with pytest.raises(ValidationError):
            TileCreate(
                tile_id="TILE_OLD_STYLE_123",
                raster_index=0,
                stage_position={"x": 100.0, "y": 200.0},
                raster_position={"row": 0, "col": 0},
                focus_score=0.95,
                min_value=0.0,
                max_value=255.0,
                mean_value=128.0,
                std_value=25.0,
                image=_tile_image("TILE_001.tif"),
            )

    def test_tile_create_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            TileCreate(
                raster_index=0,
                stage_position={"x": 100.0, "y": 200.0},
                raster_position={"row": 0, "col": 0},
                focus_score=0.95,
                min_value=0.0,
                max_value=255.0,
                mean_value=128.0,
                std_value=25.0,
                image=_tile_image("TILE_001.tif"),
                custom_field="extra_data",
            )


class TestTileResponse:
    def test_valid_tile_response(self):
        tile = TileResponse(
            tile_id="TILE_001",
            acquisition_id="ACQ_001",
            raster_index=0,
            stage_position={"x": 100.0, "y": 200.0},
            raster_position={"row": 0, "col": 0},
            retake=0,
            focus_score=0.95,
            min_value=0.0,
            max_value=255.0,
            mean_value=128.0,
            std_value=25.0,
            image=_tile_image("TILE_001.tif"),
        )
        assert tile.tile_id == "TILE_001"
        assert tile.acquisition_id == "ACQ_001"


class TestTileBase:
    def test_tile_base_all_optional(self):
        tile = TileBase()
        assert tile.stage_position is None
        assert tile.focus_score is None

    def test_tile_base_with_values(self):
        tile = TileCreate(
            raster_index=0,
            stage_position={"x": 0, "y": 0},
            raster_position={"row": 0, "col": 0},
            focus_score=0.9,
            image=_tile_image("image.tif"),
        )
        assert tile.focus_score == 0.9
        assert tile.image == FileObject(protocol="s3", server="http://localhost:9000", bucket="tiles", key="image.tif")

    def test_tile_base_with_stage_position(self):
        tile = TileBase(stage_position={"x": 100, "y": 200})
        assert tile.stage_position is not None
        assert tile.stage_position.x == 100
        assert tile.stage_position.y == 200

    def test_tile_base_stage_position_rejects_extra_fields(self):
        with pytest.raises(ValidationError):
            TileBase(stage_position={"x": 100, "y": 200, "w": 300})


class TestTileStatsOptional:
    def test_tile_create_without_stats(self):
        tile = TileCreate(
            raster_index=0,
            stage_position={"x": 1.0, "y": 2.0},
            raster_position={"row": 0, "col": 0},
            image=_tile_image("tile.tif"),
        )
        assert [
            tile.focus_score,
            tile.min_value,
            tile.max_value,
            tile.mean_value,
            tile.std_value,
        ] == [None] * 5

    def test_tile_response_without_stats(self):
        tile = TileResponse(
            tile_id="TILE_001",
            acquisition_id="ACQ_001",
            raster_index=0,
            stage_position={"x": 100.0, "y": 200.0},
            raster_position={"row": 0, "col": 0},
            retake=0,
            image=_tile_image("TILE_001.tif"),
        )
        assert [
            tile.focus_score,
            tile.min_value,
            tile.max_value,
            tile.mean_value,
            tile.std_value,
        ] == [None] * 5

    def test_tile_focus_score_accepts_null(self):
        assert TileFocusScore(tile_id="TILE_001", raster_index=0, focus_score=None).focus_score is None


class TestTileUpdate:
    @pytest.mark.parametrize("field", ["stage_position", "raster_position", "image"])
    def test_null_rejected_for_a_not_null_column(self, field):
        with pytest.raises(ValidationError):
            TileUpdate(**{field: None})

    def test_omitted_fields_stay_unset(self):
        assert TileUpdate(focus_score=0.5).model_dump(exclude_unset=True) == {"focus_score": 0.5}

    def test_image_can_be_updated(self):
        image = _tile_image("tile.tif")
        assert TileUpdate(image=image).model_dump(mode="json", exclude_unset=True) == {"image": image}

    @pytest.mark.parametrize("key", ["tile.tif", "/tile.tif", "//tile.tif"])
    def test_image_key_strips_leading_slash(self, key):
        assert TileUpdate(image=_tile_image(key)).image.key == "tile.tif"

    @pytest.mark.parametrize("key", ["", "/"])
    def test_empty_image_key_rejected(self, key):
        with pytest.raises(ValidationError):
            TileUpdate(image=_tile_image(key))

    def test_invalid_image_is_rejected(self):
        with pytest.raises(ValidationError):
            TileUpdate(image={"bucket": "images", "key": "tile.tif"})

    @pytest.mark.parametrize(
        "field",
        [
            "focus_score",
            "min_value",
            "max_value",
            "mean_value",
            "std_value",
            "matcher",
            "supertile_id",
            "supertile_raster_position",
        ],
    )
    def test_null_accepted_for_a_nullable_field(self, field):
        assert TileUpdate(**{field: None}).model_dump(exclude_unset=True) == {field: None}


class TestTileCreatePositionValidation:
    @staticmethod
    def _create(**overrides):
        payload = {
            "raster_index": 0,
            "stage_position": {"x": 1.0, "y": 2.0},
            "raster_position": {"row": 0, "col": 0},
            "focus_score": 0.5,
            "min_value": 0,
            "max_value": 255,
            "mean_value": 128,
            "std_value": 10,
            "image": _tile_image("tile.tif"),
        }
        payload.update(overrides)
        return TileCreate(**payload)

    @pytest.mark.parametrize(
        "stage_position",
        [
            pytest.param({}, id="empty"),
            pytest.param({"X": 1.0, "Y": 2.0}, id="wrong_case"),
            pytest.param({"x": 1.0}, id="missing_y"),
            pytest.param({"x": 1.0, "y": 2.0, "w": 3.0}, id="extra_key"),
        ],
    )
    def test_bad_stage_position_fails_before_the_http_call(self, stage_position):
        with pytest.raises(ValidationError):
            self._create(stage_position=stage_position)

    @pytest.mark.parametrize(
        "raster_position",
        [
            pytest.param({}, id="empty"),
            pytest.param({"Row": 0, "Col": 0}, id="wrong_case"),
            pytest.param({"row": 0}, id="missing_col"),
        ],
    )
    def test_bad_raster_position_fails_before_the_http_call(self, raster_position):
        with pytest.raises(ValidationError):
            self._create(raster_position=raster_position)

    def test_valid_positions_are_parsed_into_models(self):
        tile = self._create()
        assert tile.stage_position.x == 1.0
        assert tile.raster_position.col == 0
