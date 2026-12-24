"""config_ui.py: UI metadata on config dataclass fields (Qt-free)."""
import unittest
from dataclasses import dataclass, field

from mousekontrol.config_ui import UiMeta, field_default, list_ui_fields, ui


@dataclass
class Sample:
    flag: bool = field(default=True, metadata=ui("Flag"))
    count: int = field(default=3, metadata=ui("Count", min=1, max=9, restart=True))
    gain: float = field(default=0.5, metadata=ui("Gain", min=0.0, max=1.0, step=0.05, help="h"))
    hidden: float = 1.0


class TestConfigUi(unittest.TestCase):
    def test_only_annotated_fields_are_listed_in_declaration_order(self):
        names = [f.name for f in list_ui_fields(Sample())]
        self.assertEqual(names, ["flag", "count", "gain"])

    def test_kinds_distinguish_bool_int_float(self):
        kinds = {f.name: f.kind for f in list_ui_fields(Sample())}
        self.assertEqual(kinds, {"flag": "bool", "count": "int", "gain": "float"})

    def test_meta_and_current_value_are_carried(self):
        s = Sample()
        s.gain = 0.75
        gain = next(f for f in list_ui_fields(s) if f.name == "gain")
        self.assertEqual(gain.value, 0.75)
        self.assertEqual(gain.meta, UiMeta("Gain", 0.0, 1.0, 0.05, "h", False))
        count = next(f for f in list_ui_fields(s) if f.name == "count")
        self.assertTrue(count.meta.restart)

    def test_field_default_ignores_current_value(self):
        s = Sample()
        s.count = 7
        self.assertEqual(field_default(s, "count"), 3)

    def test_unsupported_value_type_raises(self):
        @dataclass
        class Bad:
            items: list = field(default_factory=list, metadata=ui("Items"))

        with self.assertRaises(TypeError):
            list_ui_fields(Bad())


class TestDeclaredKind(unittest.TestCase):
    """Kind comes from the declared default; the YAML-loaded runtime value may disagree."""

    def _field(self, cfg, name):
        return next(f for f in list_ui_fields(cfg) if f.name == name)

    def test_int_in_a_float_field_stays_float_and_is_presented_as_float(self):
        s = Sample()
        s.gain = 1
        gain = self._field(s, "gain")
        self.assertEqual(gain.kind, "float")
        self.assertIsInstance(gain.value, float)
        self.assertEqual(gain.value, 1.0)

    def test_non_numeric_value_in_a_float_field_reports_the_default(self):
        s = Sample()
        s.gain = "fast"
        gain = self._field(s, "gain")
        self.assertEqual((gain.kind, gain.value), ("float", 0.5))

    def test_float_in_an_int_field_reports_the_default(self):
        s = Sample()
        s.count = 2.5
        count = self._field(s, "count")
        self.assertEqual((count.kind, count.value), ("int", 3))

    def test_bool_field_stays_bool_and_int_is_not_accepted_as_bool(self):
        s = Sample()
        self.assertEqual(self._field(s, "flag").kind, "bool")
        s.flag = 0
        flag = self._field(s, "flag")
        self.assertEqual((flag.kind, flag.value), ("bool", True))

    def test_bool_in_a_numeric_field_reports_the_default(self):
        s = Sample()
        s.count = True
        s.gain = False
        self.assertEqual(self._field(s, "count").value, 3)
        self.assertEqual(self._field(s, "gain").value, 0.5)


class TestRealConfigsAreAnnotated(unittest.TestCase):
    def test_every_gesture_config_exposes_enabled_and_tunables(self):
        from mousekontrol.gestures.registry import discover

        for name, reg in discover().items():
            cfg = reg.config_class()
            fields_by_name = {f.name: f for f in list_ui_fields(cfg)}
            self.assertIn("enabled", fields_by_name, name)
            self.assertTrue(fields_by_name["enabled"].meta.restart, name)
            self.assertGreater(len(fields_by_name), 1, f"{name} exposes no tunables")
            self.assertNotIn("priority", fields_by_name, name)

    def test_numeric_defaults_are_inside_declared_ranges(self):
        from mousekontrol.config import CameraConfig, MotionConfig
        from mousekontrol.gestures.registry import discover

        configs = [reg.config_class() for reg in discover().values()]
        configs += [CameraConfig(), MotionConfig()]
        for cfg in configs:
            for f in list_ui_fields(cfg):
                if f.kind == "bool":
                    continue
                self.assertIsNotNone(f.meta.min, f"{type(cfg).__name__}.{f.name} needs min")
                self.assertIsNotNone(f.meta.max, f"{type(cfg).__name__}.{f.name} needs max")
                self.assertLessEqual(f.meta.min, f.value, f"{type(cfg).__name__}.{f.name}")
                self.assertLessEqual(f.value, f.meta.max, f"{type(cfg).__name__}.{f.name}")

    def test_camera_exposes_the_dynamic_framerate_switch_default_on(self):
        from mousekontrol.config import CameraConfig

        cfg = CameraConfig()
        self.assertIs(cfg.disable_dynamic_framerate, True)
        fields = {f.name: f for f in list_ui_fields(cfg)}
        self.assertEqual(fields["disable_dynamic_framerate"].kind, "bool")
        self.assertTrue(fields["disable_dynamic_framerate"].meta.restart)

    def test_camera_fields_and_one_euro_motion_fields_require_restart(self):
        from mousekontrol.config import CameraConfig, MotionConfig

        for f in list_ui_fields(CameraConfig()):
            self.assertTrue(f.meta.restart, f"camera.{f.name}")
        motion = {f.name: f.meta.restart for f in list_ui_fields(MotionConfig())}
        self.assertTrue(motion["smooth_beta"])
        self.assertTrue(motion["min_cutoff"])
        self.assertFalse(motion["roi_margin_x"])
        self.assertFalse(motion["max_delta"])


if __name__ == "__main__":
    unittest.main()
