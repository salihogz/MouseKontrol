"""setup_logging() runs on every Daemon construction (GUI 'Apply and restart' creates a new
Daemon each time): it must not leak the previous handlers' file descriptors."""
import os
import sys
import tempfile
import unittest

from mousekontrol.config import LoggingConfig
from mousekontrol.logging_setup import setup_logging


class TestSetupLoggingDoesNotLeak(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "counts descriptors through /proc")
    def test_repeated_setup_closes_the_previous_handlers(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = LoggingConfig(dir=tmp)
            name = "mousekontrol-leaktest"
            logger = setup_logging(cfg, name)
            first_handlers = list(logger.handlers)
            fds_before = len(os.listdir("/proc/self/fd"))
            for _ in range(20):
                logger = setup_logging(cfg, name)
            self.addCleanup(lambda: [h.close() for h in logger.handlers])
            self.assertEqual(len(logger.handlers), 2)
            self.assertEqual(len(os.listdir("/proc/self/fd")), fds_before)
            file_handler = first_handlers[0]
            self.assertIsNone(file_handler.stream, "old RotatingFileHandler must be closed")

    def test_log_lines_carry_the_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            logger = setup_logging(LoggingConfig(dir=tmp), "mousekontrol-datetest")
            logger.info("hello")
            for h in logger.handlers:
                h.close()
            with open(os.path.join(tmp, "mousekontrol.log"), encoding="utf-8") as f:
                self.assertRegex(f.read(), r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}\] INFO")


if __name__ == "__main__":
    unittest.main()
