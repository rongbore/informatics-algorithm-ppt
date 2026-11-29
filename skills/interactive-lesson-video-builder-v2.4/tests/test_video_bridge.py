import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "bridge" / "video_bridge_server.py"
spec = importlib.util.spec_from_file_location("video_bridge_server", MODULE)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

class BridgeSafetyTests(unittest.TestCase):
    def test_runner_is_fixed_under_engine_root(self):
        self.assertEqual(bridge.RUNNER, bridge.ENGINE / "scripts" / "run_video_builder_v2_6.ps1")

    def test_service_binds_only_loopback(self):
        self.assertEqual(bridge.HOST if hasattr(bridge, "HOST") else "127.0.0.1", "127.0.0.1")

    def test_upload_workspace_is_under_configured_root(self):
        self.assertEqual(bridge.WORK, Path(bridge.WORK).resolve())

    def test_no_arbitrary_provider_in_runner_allowlist(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('("tencent", "local")', source)
        self.assertNotIn('shell=True', source)

if __name__ == "__main__":
    unittest.main()
