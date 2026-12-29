"""Local-only usage log: ``POST /api/usage/events`` + ``GET /api/usage/summary``.

The vendored ``src/usage_log.py`` owns the contract (kinds, id pattern, device
classes — no content, names, queries or IPs); this module only picks where the
SQLite file lives. It is resolved through the fleet's ``runtime_data`` helper,
``<root>/<app slug>/usage.sqlite3`` — the path
project-scaffolding's ``scripts/usage_summary.py --app <app slug>``
reads. ``GROCERY_SHOPPING_AUTOMATION_DATA_DIR`` redirects it (tests and the
synthetic design-review instance set it so they never touch the real file).

The router needs no ``dependencies=``: ``BearerTokenMiddleware`` already guards
every non-exempt path, loopback bypass included.
"""

from src.runtime_data import runtime_db_path
from src.usage_log import usage_router

APP_SLUG = "grocery-shopping-automation"  # term-app-exempt: this app's fixed identifier

# No `create=True`: importing the app must not create a directory (a test run
# or a stripped checkout would litter the data root); `UsageLog` creates its
# parent on the first write.
USAGE_DB = runtime_db_path(APP_SLUG, "usage.sqlite3")
router = usage_router(USAGE_DB)
