"""The request models share their run_id, ROI, sampling-mode and time-range rules, with one wording."""

import pytest
from pydantic import ValidationError

RUN_ID = "20260101T000000Z_aaaaaaaa"
QUAD = [[0, 0], [10, 0], [10, 10], [0, 10]]
MODELS = {
    "RunRequest": {"run_id": RUN_ID, "roi_quad": QUAD, "branches": ["B1_HOMOGRAPHY_RPCA"]},
    "WindowExportRequest": {"run_id": RUN_ID, "roi_quad": QUAD},
    "ReanalyzeRoiRequest": {"run_id": RUN_ID, "roi_quad": QUAD},
    "ReimportRangeRequest": {"run_id": RUN_ID},
}


@pytest.mark.parametrize("name", MODELS)
@pytest.mark.parametrize("bad, message", [
    ({"run_id": "../x"}, "Invalid run_id format."),
    ({"start_sec": 2, "end_sec": 1}, "end_sec must be >= start_sec."),
    ({"start_frame": 2, "end_frame": 1}, "end_frame must be >= start_frame."),
])
def test_every_request_model_refuses_it_with_the_same_words(M, name, bad, message):
    model = getattr(M, name)
    model(**MODELS[name])
    with pytest.raises(ValidationError) as err:
        model(**{**MODELS[name], **bad})
    assert [e["msg"] for e in err.value.errors()] == [f"Value error, {message}"]


@pytest.mark.parametrize("name", ["WindowExportRequest", "ReimportRangeRequest"])
def test_unknown_sampling_mode_is_refused(M, name):
    with pytest.raises(ValidationError, match="sampling_mode must be 'step' or 'autofit'"):
        getattr(M, name)(**MODELS[name], sampling_mode="random")
