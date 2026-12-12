import re
import subprocess
import sys

import pytest

from generator import __version__
from generator.__main__ import main

SUMMARY = re.compile(r"^\d+ clients, \d+ cards, \d+ merchants$")


def test_version_is_set() -> None:
    assert __version__


def test_main_prints_summary(capsys: pytest.CaptureFixture[str]) -> None:
    main([])
    assert SUMMARY.match(capsys.readouterr().out.strip())


def test_python_m_generator_prints_summary() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "generator"], capture_output=True, text=True, check=True
    )
    assert SUMMARY.match(result.stdout.strip())


def test_main_rejects_unknown_sink() -> None:
    with pytest.raises(SystemExit):
        main(["--sink", "kafka"])
