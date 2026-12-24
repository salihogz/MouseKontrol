"""Whole-loop behavior: Daemon.run() with real gestures and cursor mapping (see rig.py)."""
import unittest

from mousekontrol.capture import CaptureState
from mousekontrol.cursor_mapper import Point
from mousekontrol.gestures.scroll import _pip_angle
from rig import STALL, Rig, buttons, fixed_config, hand, moves, position_at

LEFT_CLICK = [("down", "left"), ("up", "left")]
RIGHT_CLICK = [("down", "right"), ("up", "right")]


class FakeSink:
    def __init__(self, visible):
        self.visible = visible

    def start(self):
        pass

    def publish(self, *args):
        pass

    def stop(self):
        pass


def scroll_up_then_open(wait):
    """The cursor rests at the screen centre, the hand scrolls ~460 px away from it, opens."""
    return ([hand()] * 20 + [hand(pose="scroll")] * 3
            + [hand(y=.5 - .01 * i, pose="scroll") for i in range(1, 13)] + [hand(y=.38)] * (2 + wait))


class TestClickAfterScroll(unittest.TestCase):
    """After a scroll the pointer is held where the scroll began; a click belongs there (H1)."""
    CENTRE = (960, 540)

    def test_left_click_during_the_hold_lands_where_the_pointer_is_shown(self):
        for wait in (0, 1, 5, 15):
            with self.subTest(wait=wait):
                events = Rig().run(scroll_up_then_open(wait), [hand(y=.38, pinch=.1)] * 4, [hand(y=.38)] * 3)
                self.assertEqual(buttons(events), LEFT_CLICK)
                self.assertEqual(position_at(events, "down"), self.CENTRE)

    def test_right_click_during_the_hold_lands_where_the_pointer_is_shown(self):
        events = Rig().run(scroll_up_then_open(2), [hand(y=.38, ring=.1)] * 4, [hand(y=.38)] * 3)
        self.assertEqual(buttons(events), RIGHT_CLICK)
        self.assertEqual(position_at(events, "down"), self.CENTRE)

    def test_a_pinch_straight_out_of_the_scroll_pose_lands_there_too(self):
        steps = scroll_up_then_open(0)[:-2]
        events = Rig().run(steps, [hand(y=.38, pinch=.1)] * 4, [hand(y=.38)] * 3)
        self.assertEqual(position_at(events, "down"), self.CENTRE)

    def test_a_still_hand_does_not_turn_the_click_into_a_drag(self):
        # 0.33 s: over drag_min_hold_time, under drag_hold_time. The distance between the held
        # pointer and the hand is not movement.
        events = Rig().run(scroll_up_then_open(2), [hand(y=.38, pinch=.1)] * 9, [hand(y=.38)] * 1)
        self.assertEqual(buttons(events), [])

    def test_a_drag_starts_there_and_follows_the_hand_without_a_jump(self):
        rig = Rig()
        events = rig.run(scroll_up_then_open(2), [hand(y=.38, pinch=.1)] * 20,
                         [hand(x=.5 + .002 * i, y=.38, pinch=.1) for i in range(20)])
        self.assertEqual(position_at(events, "down"), self.CENTRE)
        down = next(i for i, e in enumerate(events) if e[1] == "down")
        path = moves(events[down:])
        self.assertTrue(all(y == 540 for _, y in path), path)
        self.assertGreater(path[-1][0], 1040)      # and it does follow the hand
        self.assertEqual(rig.held_at_end, {"left"})

    def test_a_click_after_the_hold_ended_is_at_the_hand_again(self):
        events = Rig().run(scroll_up_then_open(30), [hand(y=.38, pinch=.1)] * 4, [hand(y=.38)] * 3)
        self.assertEqual(position_at(events, "down"), moves(events)[-1])
        self.assertLess(position_at(events, "down")[1], 100)


class TestFailedRelease(unittest.TestCase):
    """A button_up that could not be written is retried on the next frame (H2)."""

    def test_after_a_drag(self):
        rig = Rig()
        events = rig.run([hand()] * 5, [hand(pinch=.1)] * 20,
                         lambda: setattr(rig.backend, "failures", 1), [hand()] * 4)
        self.assertEqual(buttons(events), LEFT_CLICK)
        self.assertEqual(rig.backend.pressed_buttons, set())

    def test_after_switching_off(self):
        for sink in (None, FakeSink(visible=True)):
            with self.subTest(watched=sink is not None):
                rig = Rig(sink=sink)

                def switch_off():
                    rig.backend.failures = 2     # the gesture's button_up and release_all()
                    rig.daemon.cmd_queue.put("deactivate")
                rig.run([hand()] * 5, [hand(pinch=.1)] * 20, switch_off, [hand()] * 4)
                self.assertEqual(rig.held_at_end, set())

    def test_while_the_camera_is_stalled(self):
        rig = Rig()
        rig.run([hand()] * 5, [hand(pinch=.1)] * 20,
                lambda: setattr(rig.backend, "failures", 2), [STALL] * 3)
        self.assertEqual(rig.held_at_end, set())

    def test_a_running_drag_is_not_released(self):
        rig = Rig()
        self.assertEqual(buttons(rig.run([hand()] * 5, [hand(pinch=.1)] * 40)), [("down", "left")])


class TestIndexAndRingTogether(unittest.TestCase):
    """The left click owns the pinch: a ring pinch that overlaps it never right-clicks (H7)."""

    def test_released_on_the_same_frame(self):
        for frames in (5, 20):       # click, drag
            with self.subTest(frames=frames):
                events = Rig().run([hand()] * 5, [hand(pinch=.1, ring=.1)] * frames, [hand()] * 6)
                self.assertEqual(buttons(events), LEFT_CLICK)

    def test_ring_released_later(self):
        for late in (1, 2, 3, 6):
            with self.subTest(late=late):
                events = Rig().run([hand()] * 5, [hand(pinch=.1, ring=.1)] * 5, [hand(ring=.1)] * late,
                                   [hand()] * 6)
                self.assertEqual(buttons(events), LEFT_CLICK)

    def test_the_next_ring_pinch_works_again(self):
        events = Rig().run([hand()] * 5, [hand(pinch=.1, ring=.1)] * 5, [hand()] * 6,
                           [hand(ring=.1)] * 5, [hand()] * 4)
        self.assertEqual(buttons(events), LEFT_CLICK + RIGHT_CLICK)

    def test_a_plain_right_click_still_works(self):
        self.assertEqual(buttons(Rig().run([hand()] * 5, [hand(ring=.1)] * 5, [hand()] * 4)), RIGHT_CLICK)


class TestShortHandLoss(unittest.TestCase):
    """The hand model losing the hand for up to 100 ms changes nothing; after that everything is
    released and reset as before (H6)."""
    DRAG = [hand(pinch=.1)] * 20

    def test_a_drag_survives_up_to_three_lost_frames(self):
        for lost in (1, 2, 3):
            with self.subTest(lost=lost):
                events = Rig().run([hand()] * 5, self.DRAG, [None] * lost, self.DRAG, [hand()] * 3)
                self.assertEqual(buttons(events), LEFT_CLICK)

    def test_a_longer_loss_releases_the_drag_while_the_hand_is_still_gone(self):
        rig = Rig()
        events = rig.run([hand()] * 5, self.DRAG, [None] * 4)
        self.assertEqual(buttons(events), LEFT_CLICK)

    def test_a_scroll_keeps_the_pointer_and_goes_on(self):
        scroll = [hand(y=.5 - .01 * i, pose="scroll") for i in range(13)]
        events = Rig().run([hand()] * 20, [hand(pose="scroll")] * 3, scroll, [None], [scroll[-1]] * 3)
        after = [e for e in events if e[0] > 20 + 3 + 13]
        self.assertEqual(set(moves(after)), {(960, 540)})

    def test_the_pointer_stays_held_after_a_scroll(self):
        events = Rig().run(scroll_up_then_open(1), [None], [hand(y=.38)] * 3)
        self.assertEqual(moves(events)[-1], (960, 540))

    def test_a_click_survives_one_lost_frame(self):
        events = Rig().run([hand()] * 5, [hand(pinch=.1)] * 3, [None], [hand()] * 4)
        self.assertEqual(buttons(events), LEFT_CLICK)

    def test_no_stale_click_when_the_hand_was_gone_longer(self):
        # The original soak-test bug: the lock survived the loss and clicked at the old place.
        for gap in ([None] * 4, [None] * 1300, [None, STALL], [None] * 2 + [STALL] * 100):
            with self.subTest(gap=len(gap)):
                events = Rig().run([hand()] * 5, [hand(pinch=.1)] * 3, gap, [hand(x=.6)] * 5)
                self.assertEqual(buttons(events), [])

    def test_no_stale_click_when_frames_were_missing_too(self):
        # One lost frame, then a long gap without frames (too short for the stall timeout).
        rig = Rig()
        events = rig.run([hand()] * 5, [hand(pinch=.1)] * 3, [None],
                         lambda: setattr(rig, "dt", 0.4), [hand(x=.6)], lambda: setattr(rig, "dt", 1 / 30),
                         [hand(x=.6)] * 4)
        self.assertEqual(buttons(events), [])

    def test_at_a_low_frame_rate_one_lost_frame_already_releases(self):
        rig = Rig()
        rig.dt = 0.2
        rig.run([hand()] * 5, self.DRAG, [None])
        self.assertEqual(rig.held_at_end, set())

    def test_switching_off_during_the_loss_releases_at_once(self):
        rig = Rig()
        rig.run([hand()] * 5, self.DRAG, [None], lambda: rig.daemon.cmd_queue.put("deactivate"), [None])
        self.assertEqual(rig.held_at_end, set())

    def test_repeated_short_losses_do_not_add_up(self):
        events = Rig().run([hand()] * 5, self.DRAG, [None, None, hand(pinch=.1)] * 10, [hand()] * 3)
        self.assertEqual(buttons(events), LEFT_CLICK)


class TestPaused(unittest.TestCase):
    """While paused with nobody watching, the hand model (half a CPU core) does not run (H13)."""

    def _paused(self, sink=None):
        config = fixed_config()
        config.daemon.start_active = False
        return Rig(config, sink)

    def test_no_detection_while_paused_and_unwatched(self):
        for sink in (None, FakeSink(visible=False)):
            rig = self._paused(sink)
            rig.run([hand()] * 10)
            self.assertEqual(rig.detect_calls, 0)

    def test_detection_goes_on_while_somebody_watches(self):
        rig = self._paused(FakeSink(visible=True))
        rig.run([hand()] * 10)
        self.assertEqual(rig.detect_calls, 10)
        rig = self._paused()
        rig.daemon.diagnostics_enabled = True
        rig.run([hand()] * 10)
        self.assertEqual(rig.detect_calls, 10)

    def test_activating_and_pausing_again(self):
        rig = self._paused()
        put = rig.daemon.cmd_queue.put
        events = rig.run([hand()] * 5, lambda: put("activate"), [hand(x=.6)] * 6, [hand(x=.6, pinch=.1)] * 20,
                         lambda: put("deactivate"), [hand(x=.6, pinch=.1)] * 5)
        self.assertEqual(buttons(events), LEFT_CLICK)
        self.assertEqual(rig.detect_calls, 5 + 20 + 1)    # a command applies one frame later


class TestBadInput(unittest.TestCase):
    def test_nan_landmarks_count_as_no_hand(self):
        nan = float("nan")
        rig = Rig(sink=FakeSink(visible=True))        # drawing them used to end the daemon
        rig.run([hand()] * 5, [hand(pinch=.1)] * 20, [[Point(nan, nan, nan)] * 21] * 6, [hand()] * 3)
        self.assertEqual(rig.held_at_end, set())
        self.assertTrue(all(0 <= x <= 1920 and 0 <= y <= 1080 for x, y in moves(rig.events_at_end)))


class TestDiagnosticsValues(unittest.TestCase):
    def _after(self, *steps):
        rig = Rig()
        rig.daemon.diagnostics_enabled = True
        seen = []
        rig.run(*steps, lambda: None, lambda: seen.append(rig.daemon.latest_diagnostics()))
        return seen[0]

    def test_cleared_when_the_camera_stops_or_the_hand_leaves(self):
        self.assertTrue(self._after([hand()] * 3))
        self.assertEqual(self._after([hand()] * 3, STALL), {})
        self.assertEqual(self._after([hand()] * 3, [None] * 6), {})

    def test_a_curled_middle_finger_is_shown_as_the_reason(self):
        pinch = self._after([hand(pose="curled_middle", pinch=.1)] * 3)["pinch_click"]
        self.assertTrue(pinch["pinch_ratio"].ok)
        self.assertFalse(pinch["middle_reach"].ok)
        self.assertTrue(self._after([hand(pinch=.1)] * 3)["pinch_click"]["middle_reach"].ok)

    def test_the_edge_distance_is_information_not_a_condition(self):
        edge = self._after([hand(x=.11, pinch=.1)] * 3)["pinch_click"]["edge_margin"]
        self.assertLess(edge.value, 0)
        self.assertEqual(edge.kind, "info")
        self.assertTrue(edge.ok)


class TestHeldButtonSafety(unittest.TestCase):
    """A held button is released whenever the program cannot see the hand any more."""

    def test_camera_without_frames(self):
        for state in CaptureState:       # RUNNING: a frozen camera, read() never returns
            with self.subTest(state=state):
                rig = Rig()
                rig.capture_state = state
                rig.run([hand()] * 5, [hand(pinch=.1)] * 20, STALL)
                self.assertEqual(rig.held_at_end, set())

    def test_no_click_or_drag_continues_after_the_camera_came_back(self):
        events = Rig().run([hand()] * 5, [hand(pinch=.1)] * 3, STALL, [hand(x=.6)] * 5)
        self.assertEqual(buttons(events), [])


class TestGestureHysteresis(unittest.TestCase):
    def test_a_pinch_between_the_two_thresholds_keeps_the_drag(self):
        # enter 0.24, exit 0.32
        rig = Rig()
        events = rig.run([hand()] * 5, [hand(pinch=.1)] * 20, [hand(pinch=.28)] * 10)
        self.assertEqual(buttons(events), [("down", "left")])
        self.assertEqual(buttons(Rig().run([hand()] * 5, [hand(pinch=.28)] * 10, [hand()] * 4)), [])

    def test_a_drag_back_to_its_start_still_follows_the_hand(self):
        # Started by movement; back near the lock before drag_hold_time.
        config = fixed_config()
        config.gestures["pinch_click"].drag_hold_time = 1.4
        rig = Rig(config)
        events = rig.run([hand()] * 10, [hand(pinch=.1)] * 3, [hand(x=.53, pinch=.1)] * 8,
                         [hand(x=.502, pinch=.1)] * 20)
        self.assertEqual(buttons(events), [("down", "left")])
        self.assertNotEqual(moves(events)[-1], (960, 540))
        self.assertEqual(rig.held_at_end, {"left"})

    def test_a_scroll_tolerates_fingers_slightly_past_the_entry_limits(self):
        # Fingertips spread past together_threshold, but within its 15 % exit slack.
        config = fixed_config()
        config.gestures["scroll"].together_threshold = 0.60   # rig hand: 0.59 knuckle widths
        start = [hand()] * 10 + [hand(pose="scroll")] * 4

        def spread(y):
            lm = hand(y=y, pose="scroll")
            lm[12] = lm[12]._replace(x=lm[12].x + 0.004)
            return lm
        wheel = [e for e in Rig(config).run(start, [spread(.5 - .01 * i) for i in range(12)]) if e[1] == "wheel"]
        self.assertGreater(sum(e[2] for e in wheel), 5)
        entered = Rig(config).run([hand()] * 10, [spread(.5 - .01 * i) for i in range(12)])
        self.assertEqual([e for e in entered if e[1] == "wheel"], [])   # it is past the entry limit

    def test_a_scroll_tolerates_a_slightly_bent_finger(self):
        # The same for the angle conditions, which get 15 degrees of exit slack.
        config = fixed_config()
        config.gestures["scroll"].straight_min_deg = 160.0
        config.gestures["scroll"].together_threshold = 1.35
        config.gestures["scroll"].max_finger_angle_deg = 45.0

        def bent(y):
            lm = hand(y=y, pose="scroll")
            lm[8] = lm[8]._replace(x=lm[6].x + 0.045)
            self.assertTrue(146 < _pip_angle(lm, (5, 6, 8)) < 159)
            return lm
        moving = [bent(.5 - .01 * i) for i in range(12)]
        events = Rig(config).run([hand()] * 10, [hand(pose="scroll")] * 4, moving)
        self.assertGreater(sum(e[2] for e in events if e[1] == "wheel"), 5)
        self.assertEqual([e for e in Rig(config).run([hand()] * 10, moving) if e[1] == "wheel"], [])

    def test_the_hold_after_a_scroll_ends_when_the_hand_is_lost(self):
        events = Rig().run(scroll_up_then_open(1), [None] * 5, [hand(y=.38)] * 3)
        self.assertLess(moves(events)[-1][1], 100)


class TestCursorLoop(unittest.TestCase):
    def test_a_returning_hand_places_the_cursor_at_once(self):
        # Without a reset the old position is blended in, or the jump is rejected for a while.
        for gap in ([None] * 6, [STALL]):
            with self.subTest(gap=gap[0]):
                events = Rig().run([hand(x=.4)] * 10, gap, [hand(x=.6)])
                expected = (0.6 - 0.32) / (1 - 2 * 0.32) * 1920
                self.assertAlmostEqual(moves(events)[-1][0], expected, delta=1)

    def test_the_image_is_mirrored_for_the_hand_model(self):
        rig = Rig()
        rig.image[:, :10] = 255        # left side of the camera image
        rig.run([hand()] * 2)
        self.assertEqual(rig.images[0][0, -1].tolist(), [255, 255, 255])
        self.assertEqual(rig.images[0][0, 0].tolist(), [0, 0, 0])

    def test_the_real_frame_rate_reaches_the_mapper(self):
        rig = Rig()
        rig.dt = 0.1
        seen, process = [], rig.daemon.mapper.process
        rig.daemon.mapper.process = lambda x, y, fps: (seen.append(fps), process(x, y, fps))[1]
        rig.run([hand()] * 4)
        self.assertAlmostEqual(seen[-1], 10, places=3)


if __name__ == "__main__":
    unittest.main()
