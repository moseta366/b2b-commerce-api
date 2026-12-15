import os
import tempfile

# Runs before any test module imports the app, so tests never touch your real .env or database.
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_tmp, "test.db").replace("\\", "/")
os.environ["FIRST_ADMIN_EMAIL"] = "admin@test.com"
os.environ["FIRST_ADMIN_PASSWORD"] = "AdminPass123"
os.environ["REQUIRE_SELLER_VERIFICATION"] = "false"
