import subprocess
import sys

import pytest

from generator import __version__
from generator.__main__ import main


def test_version_is_set() -> None:
    assert __version__


def test_main_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    main()
    assert capsys.readouterr().out.strip() == __version__


def test_python_m_generator_prints_version() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "generator"], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == __version__
