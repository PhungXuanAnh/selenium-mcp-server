import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp_server_selenium.drivers.normal_chrome import NormalChromeDriver


class ChromedriverSelectionTest(unittest.TestCase):
    def test_picks_cached_driver_of_the_running_chrome_major(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            cache = Path(home, ".cache/selenium/chromedriver/linux64")
            for version in ("158.0.8127.107", "159.0.8154.59"):
                driver = cache / version / "chromedriver"
                driver.parent.mkdir(parents=True)
                driver.touch()
            (cache / "159.0.8154.58").mkdir()

            with (
                patch.dict(os.environ, {"HOME": home}),
                patch("sys.platform", "linux"),
                patch("platform.machine", return_value="x86_64"),
            ):
                old_chrome = NormalChromeDriver._get_chromedriver_path("158.0.8127.107")
                new_chrome = NormalChromeDriver._get_chromedriver_path("159.0.8154.58")

        self.assertEqual(old_chrome, str(cache / "158.0.8127.107/chromedriver"))
        self.assertEqual(new_chrome, str(cache / "159.0.8154.59/chromedriver"))


if __name__ == "__main__":
    unittest.main()
