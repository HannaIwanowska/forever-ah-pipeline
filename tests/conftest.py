import os

# api_client reads these at import time. Setting placeholders here, before any
# test module imports it, means load_dotenv() (which does not override variables
# that are already set) never puts real credentials into the test process.
os.environ["CLIENT_ID"] = "test-client-id"
os.environ["CLIENT_SECRET"] = "test-client-secret"
