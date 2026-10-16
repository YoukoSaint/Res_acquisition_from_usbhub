import json
import time

import pytest

pytest.importorskip("PyQt5")
from PyQt5.QtWidgets import QApplication  # noqa: E402

import settings_manager  # noqa: E402
from board_selector import BoardSelector  # noqa: E402
from main_window import MainWindow  # noqa: E402
from protocol_Reshub import DEVICE_PROFILES, Sample  # noqa: E402
from units import OVERLOAD_TEXT  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_selector_is_exclusive_and_always_has_one_selection(app):
    selector = BoardSelector(DEVICE_PROFILES)
    seen = []
    selector.currentTextChanged.connect(seen.append)
    selector.setCurrentText("ER41T")
    selector.setCurrentText("ER41T")
    assert selector.currentText() == "ER41T" and seen == ["ER41T"]
    checked = [m for m, box in selector._boxes.items() if box.isChecked()]
    assert checked == ["ER41T"]
    selector._boxes["ER41T"].click()           # clicking the active box must not clear it
    assert selector._boxes["ER41T"].isChecked()


def test_selection_and_channels_survive_restart(app, isolated_settings):
    window = MainWindow(demo=True)
    window.model.setCurrentText("ER41T")
    window.channel_checks[1].setChecked(False)
    window.rate.setValue(250.0)
    window._save_settings()
    window.close()

    saved = json.loads(isolated_settings.read_text(encoding="utf-8"))
    assert saved["model"] == "ER41T"
    assert saved["board_prefs"]["ER41T"] == {"sample_rate_hz": 250.0, "channels": [0, 2, 3]}

    reopened = MainWindow(demo=True)
    assert reopened.model.currentText() == "ER41T"
    assert reopened._active_channels() == (0, 2, 3)
    assert reopened.rate.value() == 250.0
    reopened.close()


def test_each_board_remembers_its_own_rate_and_channels(app, isolated_settings):
    window = MainWindow(demo=True)
    window.model.setCurrentText("ER41T")
    window.channel_checks[3].setChecked(False)
    window.rate.setValue(100.0)
    window.model.setCurrentText("ER81C")
    assert window._active_channels() == tuple(range(8))
    window.model.setCurrentText("ER41T")
    assert window._active_channels() == (0, 1, 2)
    assert window.rate.value() == 100.0
    window.close()


def test_streaming_boards_snap_to_supported_rates(app, isolated_settings):
    window = MainWindow(demo=True)
    window.model.setCurrentText("ER41C")
    assert window.rate.value() in {2, 5, 10, 20, 50, 100, 200, 500}
    window.close()


def test_readings_at_full_scale_render_as_overload(app, isolated_settings):
    window = MainWindow(demo=True)
    window.model.setCurrentText("ER81C")
    ohms = lambda *values: Sample(time.monotonic(), values, ("Ω",) * len(values))

    window.full_scales = {0: 2_000_000.0}          # ER81C on a 0–2 MΩ range
    window._on_sample(ohms(2_001_000.0, 1_033_000.0))
    assert window.metric_labels[0].text() == OVERLOAD_TEXT
    assert window.metric_labels[1].text() == "1.033 MΩ"

    window.full_scales = {}                        # device reported no ranges
    window._on_sample(ohms(2_001_000.0))
    assert window.metric_labels[0].text() == "2.001 MΩ"
    window.close()


def test_loading_settings_does_not_write_the_file(app, isolated_settings):
    window = MainWindow(demo=True)
    assert not isolated_settings.exists() or settings_manager.load_settings(isolated_settings)["model"] == "ER21C"
    window.close()
