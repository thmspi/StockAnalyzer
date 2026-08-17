from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def rising_prices() -> pd.DataFrame:
    dates = pd.bdate_range("2005-12-01", "2008-12-31")
    close = np.linspace(50.0, 150.0, len(dates))
    return pd.DataFrame(
        {
            "date": dates,
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": 1_000_000,
        }
    )
