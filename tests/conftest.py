import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Imported first so HA's loader finds this repository's custom_components package, not another
# one on the path: without it a test file that never imports the integration itself sees
# "Integration 'pytube_player' not found".
import custom_components.pytube_player  # noqa: E402,F401
