"""``GET /api/schema``: Settings' Data structure group.

The vendored ``src/schema_routes.py`` reads the structure (never a row, and
nothing is written beside the file) and owns the route; this module only names
the app's SQLite files. The usage log is the only one: the inventory itself is
the Excel workbook.
"""

from app.middleware import require_authenticated
from app.webapp.routers.usage import USAGE_DB
from src.schema_routes import SchemaDatabase, schema_router

router = schema_router(
    [SchemaDatabase("usage", "Usage log", USAGE_DB)],
    guard=require_authenticated,
)
