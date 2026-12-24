"""Win32Backend with a recording SendInput (runs on every system), plus backend selection."""
import ctypes
import sys
import unittest

from mousekontrol.config import InputConfig
from mousekontrol.input_backend import InputBackendUnavailable, create_backend
from mousekontrol.win32_backend import Win32Backend, _Input


class TestWin32Backend(unittest.TestCase):
    def setUp(self):
        self.backend = Win32Backend(InputConfig())
        self.backend._move_settle_delay_s = self.backend._click_hold_delay_s = 0
        self.sent, self.accepted = [], 1

        def send_input(count, pointer, size):
            mi = pointer._obj.mi
            self.sent.append((mi.dwFlags, mi.dx, mi.dy, mi.mouseData))
            return self.accepted

        self.backend._send_input = send_input

    def test_struct_has_the_size_windows_expects(self):
        self.assertEqual(ctypes.sizeof(_Input), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)

    def test_move_scales_and_clamps(self):
        self.backend.move_abs(1920, 1080)
        self.backend.move_abs(-5, 540)
        self.assertEqual(self.sent, [(0x8001, 65535, 65535, 0), (0x8001, 0, 32767, 0)])

    def test_right_click_is_move_down_up(self):
        self.backend.click(0, 0, "right")
        self.assertEqual([s[0] for s in self.sent], [0x8001, 0x0008, 0x0010])
        self.assertEqual(self.backend.pressed_buttons, set())

    def test_scroll_down_is_a_negative_dword(self):
        self.backend.scroll(-2)
        self.assertEqual(self.sent, [(0x0800, 0, 0, 2 ** 32 - 240)])

    def test_blocked_release_keeps_the_button_tracked(self):
        self.backend.button_down("left")
        self.accepted = 0
        with self.assertLogs("mousekontrol", level="ERROR"):
            self.backend.button_up("left")
        self.assertEqual(self.backend.pressed_buttons, {"left"})
        self.accepted = 1
        self.backend.close()
        self.assertEqual(self.backend.pressed_buttons, set())


class TestCreateBackend(unittest.TestCase):
    def test_auto_picks_by_system(self):
        self.assertIsInstance(create_backend(InputConfig(), "win32"), Win32Backend)
        if sys.platform.startswith("linux"):
            self.assertEqual(type(create_backend(InputConfig(), "linux")).__name__, "EvdevBackend")

    def test_wrong_system_is_a_clear_error(self):
        for name, platform in (("evdev", "win32"), ("win32", "linux"), ("auto", "darwin")):
            with self.subTest(name=name, platform=platform), self.assertRaises(InputBackendUnavailable):
                create_backend(InputConfig(backend=name), platform)


if __name__ == "__main__":
    unittest.main()
