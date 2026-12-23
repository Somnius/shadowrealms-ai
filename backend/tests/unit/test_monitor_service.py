"""monitoring/monitor.py: what sets the overall performance mode, and where /status listens."""

import importlib.util
import os

import pytest

pytest.importorskip("psutil")
pytest.importorskip("GPUtil")

PATH = os.path.join(os.path.dirname(__file__), "..", "..", "..", "monitoring", "monitor.py")


@pytest.fixture(scope="module")
def mon():
    spec = importlib.util.spec_from_file_location("sr_monitor_under_test", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _gpu(mon, m, utilization, used, total=16.0):
    return mon.GPUStatus(gpu_id=0, name="gpu", utilization=utilization, memory_used=used, memory_total=total,
                         temperature=50.0, power_draw=0.0,
                         performance_mode=m._determine_gpu_performance_mode(utilization, used / total * 100))


def test_a_loaded_model_does_not_slow_the_storyteller(mon):
    m = mon.GPUResourceMonitor({})
    full_card = _gpu(mon, m, 3.0, 15.5)   # the model is loaded and idle
    busy_card = _gpu(mon, m, 95.0, 7.7)   # the model is writing a reply
    assert full_card.performance_mode == mon.PerformanceMode.SLOW  # still shown per GPU
    for gpu in (full_card, busy_card):
        assert m._determine_overall_performance_mode(10.0, 40.0, [gpu]) == mon.PerformanceMode.FAST


def test_cpu_and_ram_still_set_the_mode(mon):
    m = mon.GPUResourceMonitor({})
    assert m._determine_overall_performance_mode(95.0, 40.0, []) == mon.PerformanceMode.SLOW
    assert m._determine_overall_performance_mode(85.0, 40.0, []) == mon.PerformanceMode.MEDIUM
    assert m._determine_overall_performance_mode(10.0, 96.0, []) == mon.PerformanceMode.SLOW
    assert m._determine_overall_performance_mode(10.0, 92.0, []) == mon.PerformanceMode.MEDIUM
    assert m._determine_overall_performance_mode(10.0, 85.0, []) == mon.PerformanceMode.FAST  # a model held in RAM


def test_status_port_is_loopback_by_default_and_can_be_turned_off(mon):
    assert mon.http_bind_from_env({}) == ("127.0.0.1", 8000)
    assert mon.http_bind_from_env({"SR_MONITOR_HOST": "0.0.0.0", "SR_MONITOR_PORT": "8000"}) == ("0.0.0.0", 8000)
    for off in ("0", "", "abc", "70000"):
        assert mon.http_bind_from_env({"SR_MONITOR_PORT": off}) is None
