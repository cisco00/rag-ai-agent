import pandas as pd
from sqlalchemy import create_engine, text
from database import DatabaseManager


def test_get_table_data_caps(tmp_path):
    p = tmp_path / "t.db"
    e = create_engine(f"sqlite:///{p}")
    with e.begin() as c:
        c.execute(text("CREATE TABLE big (id INTEGER, v REAL)"))
        c.execute(text("INSERT INTO big SELECT value, value*1.5 FROM generate_series(1,10) "
                       ) ) if False else None
        for i in range(50):
            c.execute(text("INSERT INTO big VALUES (:i, :v)"), {"i": i, "v": i * 1.5})
    db = DatabaseManager(connection_string=f"sqlite:///{p}")
    df = db.get_table_data("big", max_rows=20)
    assert len(df) == 20 and df.attrs["truncated"] is True
    df = db.get_table_data("big", max_rows=100)
    assert len(df) == 50 and df.attrs["truncated"] is False
    assert len(db.get_table_data("big", max_rows=0)) == 50
