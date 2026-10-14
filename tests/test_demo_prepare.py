import tempfile
import unittest
from pathlib import Path

from demo_prepare import BROKEN_ORDER, create_demo


class DemoPrepareCase(unittest.TestCase):
    def test_demo_is_isolated_and_starts_with_broken_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            create_demo(root)
            self.assertEqual((root / "workspace" / "order.py").read_text(encoding="utf-8"),
                             BROKEN_ORDER)
            self.assertTrue((root / "workspace" / "test_order.py").is_file())
            self.assertTrue((root / "agent" / "__main__.py").is_file())
            self.assertTrue((root / "policy.json").is_file())
            with self.assertRaises(ValueError):
                create_demo(root)
