# SPDX-License-Identifier: Apache-2.0
import pytest

from lpl_g1 import ROOT, pins


@pytest.fixture(scope="session", autouse=True)
def pinned_files():
    """Tests run offline against staged pinned upstream files, verified by sha256."""
    pins.verify(ROOT)
