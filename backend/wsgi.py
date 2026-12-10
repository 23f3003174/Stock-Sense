"""WSGI entry point for free hosts that only run WSGI apps (e.g. PythonAnywhere free plan).

FastAPI is an ASGI app; a2wsgi wraps it so a WSGI server can run it. The database is a
SQLite file next to this one (backend/stocksaathi.db) unless STOCKSAATHI_DB_PATH is set,
so on a host with a persistent disk the shops' data survives restarts.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from a2wsgi import ASGIMiddleware  # noqa: E402

from app.main import app, prepare_database  # noqa: E402

prepare_database()
application = ASGIMiddleware(app)
