import pytest

from services import stt_engine as se
from services.request_validation import RequestValidationError


def test_defaults_and_bad_values_read_as_default():
    assert se.read_config(lambda k: None) == se.DEFAULTS
    bad = {"stt_engine": "x", "stt_tinyasr_threads": "99", "stt_tinyasr_beam": "a", "stt_tinyasr_flag": "2"}
    assert se.read_config(bad.get) == se.DEFAULTS


def test_round_trip_through_settings():
    cfg = se.validate_config({"engine": "tinyasr", "threads": 6, "beam": 2, "retry_empty": False, "tinyasr_flag": 0.8})
    stored = se.to_settings(cfg)
    assert se.read_config(stored.get) == cfg
    assert se.to_settings(se.DEFAULTS) == {k: None for k in se.SETTINGS.values()}


def test_partial_put_keeps_current():
    cur = dict(se.DEFAULTS, threads=6)
    assert se.validate_config({"beam": 1}, cur) == dict(cur, beam=1)


@pytest.mark.parametrize("body", [[], {"engine": "vosk"}, {"threads": 0}, {"threads": True}, {"beam": 9},
                                  {"retry_empty": "yes"}, {"tinyasr_flag": 0.2}, {"other": 1}])
def test_strict(body):
    with pytest.raises(RequestValidationError):
        se.validate_config(body)


def test_fields_and_flag():
    cfg = dict(se.DEFAULTS)
    assert se.stt_fields(cfg) == {"engine": "auto", "threads": "4", "beam": "4", "retry_empty": "1"}
    assert se.flag_for(cfg, {"engine": "tinyasr"}, 0.7) == 0.9
    assert se.flag_for(cfg, {"engine": "whisper"}, 0.7) == 0.7
    assert se.flag_for(cfg, {}, 0.7) == 0.7
