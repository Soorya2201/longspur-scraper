"""Shared fixtures: the real profile (so tests check the filters you actually run) and a scan context with a
throwaway description cache. Network calls are replaced per test; nothing here touches the internet."""
from pathlib import Path

import pytest
import yaml

from longspur.classify import TitleGate
from longspur.sources import Ctx, DescCache

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(scope="session")
def profile():
    return yaml.safe_load((ROOT / "config" / "profile.yaml").read_text())


@pytest.fixture
def ctx(profile, tmp_path):
    return Ctx(profile=profile, gate=TitleGate(profile), cache=DescCache(tmp_path / "cache.json.gz"))


def fixture(name: str) -> str:
    return (FIX / name).read_text()
