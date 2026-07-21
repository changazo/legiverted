from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from legiverted.config import PROFILE_NAMES, load_profile
from legiverted.models import PipelineConfig

ROOT = Path(__file__).resolve().parents[2]
CONFIG_ROOT = ROOT / "configs"
PACKAGED_ROOT = ROOT / "src" / "legiverted" / "profiles"


def _yaml(path: Path) -> dict[str, object]:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def test_repository_and_packaged_profiles_are_exact_mirrors_and_validate() -> None:
    assert {path.stem for path in CONFIG_ROOT.glob("*.yaml")} == set(PROFILE_NAMES)
    assert {path.stem for path in PACKAGED_ROOT.glob("*.yaml")} == set(PROFILE_NAMES)

    for profile in PROFILE_NAMES:
        repository_path = CONFIG_ROOT / f"{profile}.yaml"
        packaged_path = PACKAGED_ROOT / f"{profile}.yaml"
        assert repository_path.read_bytes() == packaged_path.read_bytes()
        raw = _yaml(repository_path)
        assert raw["profile"] == profile
        expected = PipelineConfig.model_validate(raw)
        assert load_profile(profile).model_dump() == expected.model_dump()
        assert expected.semantic.minimum_page_order_confidence == pytest.approx(
            expected.qa.minimum_page_order_confidence
        )


def test_docling_enrichment_profile_defaults_are_conservative_and_explicit() -> None:
    expected_enabled = {
        "fast": False,
        "standard": False,
        "academic": True,
        "strict-citation": True,
    }
    for profile, enrichments_enabled in expected_enabled.items():
        config = load_profile(profile).docling
        assert config.classify_pictures is enrichments_enabled
        assert config.picture_images_scale == pytest.approx(2.0)
        assert config.page_batch_size == 1
        assert config.cache_enabled is True


def test_every_checked_in_yaml_is_parseable_and_known_to_the_config_model() -> None:
    paths = sorted(CONFIG_ROOT.glob("*.yaml"))
    paths.extend(sorted(PACKAGED_ROOT.glob("*.yaml")))
    paths.extend(sorted((ROOT / "examples").glob("*.yaml")))
    assert len(paths) >= 9
    for path in paths:
        PipelineConfig.model_validate(_yaml(path))


@pytest.mark.parametrize(
    "malformed",
    [
        {"semnatic": {"enabled": False}},
        {"semantic": {"minimum_page_order_confidnce": 0.9}},
        {"ocr": {"raster_min_confidnce": 90}},
        {"docling": {"enrich_formula": True}},
        {"docling": {"enrich_formulas": True}},
        {"docling": {"enrich_code": True}},
        {"qa": {"unknown_policy": True}},
    ],
)
def test_unknown_configuration_keys_fail_loudly(malformed: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PipelineConfig.model_validate(malformed)


@pytest.mark.parametrize(
    "malformed",
    [
        {"render_dpi": 0},
        {"chunk_max_chars": 0},
        {"ocr": {"languages": []}},
        {"ocr": {"raster_min_confidence": 101}},
        {"docling": {"page_batch_size": 0}},
        {"docling": {"picture_images_scale": 0.1}},
        {"docling": {"picture_images_scale": 5.0}},
        {"semantic": {"minimum_docling_mapping_ratio": 1.1}},
        {"grobid": {"timeout_seconds": 0}},
    ],
)
def test_out_of_range_configuration_values_fail_loudly(
    malformed: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        PipelineConfig.model_validate(malformed)
