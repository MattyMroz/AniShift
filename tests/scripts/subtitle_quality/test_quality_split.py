from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from anishift.paths import quality_dir
from scripts.subtitle_quality.split import DATASET_NAME, STYLE_LABELS_NAME, measure

if TYPE_CHECKING:
    from pathlib import Path

    from scripts.subtitle_quality.split import Score

_QUALITY: Final[Path] = quality_dir()


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(
    not (_QUALITY / DATASET_NAME).is_dir() or not (_QUALITY / STYLE_LABELS_NAME).is_dir(),
    reason="labelled subtitle files are not available",
)
def test_measure_labelled_files_loses_no_speech_and_reads_no_more_signs_than_accepted() -> None:
    total: Score = measure(_QUALITY)["all"]

    assert total["speech"] - total["speech read"] == 0
    assert total["shown read"] <= 34
    assert total["song read"] <= 406
    assert total["styles right"] >= 968
