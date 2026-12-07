"""Imported first by every test module: the tests use their own settings file and the open-source
flow, whatever the user saved (a Gowin setup script, the Gowin flow, recent projects)."""
import atexit
import os
import shutil
import tempfile

_dir = tempfile.mkdtemp(prefix="mkbus_test_settings_")
atexit.register(shutil.rmtree, _dir, ignore_errors=True)
os.environ["MKBUS_SETTINGS"] = os.path.join(_dir, "settings.json")
os.environ["MKBUS_FLOW"] = "oss"
os.environ.pop("MKBUS_GOWIN_SETUP", None)
os.environ.pop("MKBUS_SIM_MODELS", None)
