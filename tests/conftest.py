import sqlite3

import pytest

from . import factories


@pytest.fixture
def temp_db(tmp_path):
    db_path = tmp_path / 'test.db'
    conn = sqlite3.connect(str(db_path))
    yield conn
    conn.close()

@pytest.fixture
def sample_config():
    return factories.make_config()

@pytest.fixture
def sample_event():
    return factories.make_event()
