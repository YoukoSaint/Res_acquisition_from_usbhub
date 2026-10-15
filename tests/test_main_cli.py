import pytest

import main


def test_default_is_qt():
    args = main.parse_args([])
    assert args.ui == "qt" and args.demo is False


def test_web_defaults_to_loopback():
    args = main.parse_args(["--ui", "web", "--demo"])
    assert (args.ui, args.host, args.port, args.demo) == ("web", "127.0.0.1", 8000, True)


def test_non_loopback_host_needs_explicit_opt_in(capsys):
    with pytest.raises(SystemExit):
        main.parse_args(["--ui", "web", "--host", "0.0.0.0"])
    assert "--allow-remote" in capsys.readouterr().err
    args = main.parse_args(["--ui", "web", "--host", "0.0.0.0", "--allow-remote"])
    assert args.host == "0.0.0.0"


@pytest.mark.parametrize("flag", [["--port", "9000"], ["--host", "127.0.0.1"], ["--no-browser"], ["--allow-remote"]])
def test_web_flags_are_rejected_for_qt(flag):
    with pytest.raises(SystemExit):
        main.parse_args(flag)


@pytest.mark.parametrize("port", ["0", "70000", "abc"])
def test_invalid_port_is_rejected(port):
    with pytest.raises(SystemExit):
        main.parse_args(["--ui", "web", "--port", port])
