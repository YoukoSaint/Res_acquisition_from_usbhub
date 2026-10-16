import asyncio
import logging
import math

import pytest

from protocol_Reshub import DEVICE_PROFILES, Sample
from web_service import (
    AcquisitionService, ServiceError, _warn_on_model_mismatch, batch_message, validate_run,
)


def test_validate_run_accepts_valid_request():
    profile, channels = validate_run("ER41T", 250.0, [3, 1, 1])
    assert profile.model == "ER41T"
    assert channels == (1, 3)


@pytest.mark.parametrize("model, rate, channels", [
    ("NOPE", 10, [0]),
    ("ER41T", 10, []),
    ("ER41T", 10, [4]),
    ("ER41T", 10, [-1]),
    ("ER41T", 2000.1, [0]),
    ("ER21C", 250, [0]),       # not one of the streaming modes
    ("ER21C", 10, [2]),        # ER21C only has CH0..CH1
])
def test_validate_run_rejects_bad_requests(model, rate, channels):
    with pytest.raises(ServiceError) as info:
        validate_run(model, rate, channels)
    assert info.value.status == 422


def test_batch_message_is_json_safe_and_drops_empty_channels():
    samples = [
        Sample(10.0, (1.0, float("nan"), float("inf")), ("Ω", "Ω", "Ω")),
        Sample(10.5, (2.0, float("nan"), 3.0), ("Ω", "Ω", "Ω")),
    ]
    message = batch_message(samples, origin=9.0, convert_units=False)
    assert message["t"] == [1.0, 1.5]
    assert message["ch"]["0"] == [1.0, 2.0]
    assert "1" not in message["ch"]                 # all-NaN channel is omitted
    assert message["ch"]["2"] == [None, 3.0]        # inf becomes null, never invalid JSON


def test_batch_message_converts_units_for_request_response_boards():
    samples = [Sample(1.0, (1.5, 2.0), ("kΩ", "MΩ"))]
    message = batch_message(samples, origin=0.0, convert_units=True)
    assert message["ch"]["0"] == [1500.0]
    assert message["ch"]["1"] == [2_000_000.0]


def test_profiles_expose_expected_boards():
    assert list(DEVICE_PROFILES) == ["ER21C", "ER41C", "ER81C", "ERK1C", "ER21T", "ER41T"]
    assert DEVICE_PROFILES["ERK1C"].channels == 20
    assert DEVICE_PROFILES["ER21C"].experimental is False
    # ER81C has been run on hardware, so it carries a measurement note instead.
    assert DEVICE_PROFILES["ER81C"].experimental is False
    assert "Measured on hardware" in DEVICE_PROFILES["ER81C"].note
    assert all(DEVICE_PROFILES[m].experimental for m in ("ER41C", "ERK1C"))


def _run(coro):
    return asyncio.run(coro)


def test_demo_service_streams_and_stops():
    async def scenario():
        service = AcquisitionService(demo=True)
        await service.start_background()
        queue = service.add_client()
        assert (await queue.get())["type"] == "status"
        await service.start("ER21C", 50.0, [0, 1])
        kinds = set()
        for _ in range(6):
            message = await asyncio.wait_for(queue.get(), 2)
            kinds.add(message["type"])
            if message["type"] == "batch":
                assert set(message["ch"]) <= {"0", "1"}
                assert all(v is None or math.isfinite(v) for col in message["ch"].values() for v in col)
        assert "batch" in kinds
        with pytest.raises(ServiceError) as info:
            await service.start("ER21C", 50.0, [0])
        assert info.value.status == 409
        await service.stop()
        assert service._running is False
        await service.shutdown()
    _run(scenario())


def test_slow_client_drops_oldest_messages_instead_of_blocking():
    async def scenario():
        service = AcquisitionService(demo=True)
        await service.start_background()
        queue = service.add_client()
        for number in range(queue.maxsize + 50):
            service.publish({"type": "log", "message": str(number)})
        assert queue.qsize() == queue.maxsize
        newest = None
        while not queue.empty():
            newest = queue.get_nowait()
        assert newest["message"] == str(queue.maxsize + 49)
        await service.shutdown()
    _run(scenario())


def test_state_message_carries_full_scale_limits_for_the_browser():
    service = AcquisitionService(demo=True)
    assert service.state_message()["full_scale_ohms"] == {}
    assert service.state_message()["detected"] is None
    service._full_scales = {0: 2_000_000.0}
    service._detected = "ER81C"
    # JSON object keys are strings, so the browser can index by channel number.
    message = service.state_message()
    assert message["full_scale_ohms"] == {"0": 2_000_000.0}
    assert message["detected"] == "ER81C"


def test_starting_another_boards_profile_on_a_detected_device_warns(caplog):
    with caplog.at_level(logging.WARNING):
        _warn_on_model_mismatch("ER81C", "ER21C")
    assert "ER81C is connected" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        _warn_on_model_mismatch("ER81C", "ER81C")
        _warn_on_model_mismatch(None, "ER81C")     # nothing detected yet
    assert caplog.text == ""


def test_connect_is_refused_in_demo_mode():
    async def scenario():
        service = AcquisitionService(demo=True)
        await service.start_background()
        with pytest.raises(ServiceError) as info:
            await service.connect("COM1", 115200)
        assert info.value.status == 409
        await service.shutdown()
    _run(scenario())
