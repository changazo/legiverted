from legiverted.models import NormalizationConfig
from legiverted.normalize.text import normalize_text


def test_normalization_is_conservative_by_default() -> None:
    config = NormalizationConfig()
    source = "A\u00a0word-\ncontinued\r\n\x00end"
    assert normalize_text(source, config) == "A word-\ncontinued\nend"


def test_optional_dehyphenation() -> None:
    config = NormalizationConfig(dehyphenate_within_page=True)
    assert normalize_text("measur-\nement", config) == "measurement"
