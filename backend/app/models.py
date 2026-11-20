"""Import every area's models so SQLAlchemy/Alembic see all tables.

Add a line here when you create a new models module.
"""

from app.auth import models as auth_models  # noqa: F401
from app.catalog import models as catalog_models  # noqa: F401
from app.loans import models as loans_models  # noqa: F401
from app.notifications import models as notification_models  # noqa: F401
from app.orgs import models as org_models  # noqa: F401
from app.reservations import models as reservation_models  # noqa: F401
