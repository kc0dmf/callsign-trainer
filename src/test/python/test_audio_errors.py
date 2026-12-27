import io
import unittest
from unittest.mock import Mock, patch
from wave import open as open_wav

# These tests need neither simpleaudio nor an audio device.
with patch.dict("sys.modules", simpleaudio=Mock()):
    from src.main.python import callsign


def make_wav(data=b"\x01\x02"):
    stream = io.BytesIO()
    with open_wav(stream, "wb") as recording:
        recording.setparams((1, 1, 8000, 0, "NONE", "not compressed"))
        recording.writeframes(data)
    return stream.getvalue()


class AudioErrorTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.audio = Mock()
        self.wav = make_wav()
        self.opened = []
        self.missing = set()

        def open_clip(filename, mode):
            self.opened.append(filename)
            # A file can disappear between the first play and a replay.
            if (filename, self.opened.count(filename)) in self.missing:
                raise FileNotFoundError(filename)
            return open_wav(io.BytesIO(self.wav), mode)

        for change in (patch("sys.stdout", self.output),
                       patch.object(callsign, "sa", self.audio),
                       patch("wave.open", open_clip),
                       patch("time.sleep")):
            change.start()
            self.addCleanup(change.stop)

    def run_session(self, answers, calls=()):
        calls = iter(calls)

        def next_call():
            call = next(calls)
            callsign.set_stats_callsign_size(1, 1, call)
            return call

        with patch("builtins.input", side_effect=answers) as ask, \
                patch.object(callsign, "randomize_callsign", next_call), \
                patch("random.randint", return_value=1):
            callsign.main()
        self.assertEqual(ask.call_count, len(answers))
        self.prompts = [call.args[0] for call in ask.call_args_list]
        return self.output.getvalue()

    def test_bad_header_empty_and_truncated_recordings_are_not_played(self):
        for data in (b"not a wave file", b"", make_wav(b""), self.wav[:-1]):
            with self.subTest(data=data):
                self.wav = data
                self.assertFalse(callsign.play_audio("bad.wav"))
        self.audio.WaveObject.assert_not_called()
        self.assertIn("bad.wav", self.output.getvalue())

    def test_play_and_wait_errors_are_reported(self):
        play = self.audio.WaveObject.return_value.play
        for operation in (play, play.return_value.wait_done):
            with self.subTest(operation=operation):
                operation.side_effect = RuntimeError("device offline")
                self.assertFalse(callsign.play_audio("clip.wav"))
                operation.assert_called_once()
                operation.side_effect = None
        self.assertIn("device offline", self.output.getvalue())

    def test_missing_middle_digit_stops_before_guessing(self):
        digit = "../resource/fast/1-m.wav"
        self.missing.add((digit, 1))
        output = self.run_session(["F", ""], ["N1A"])
        self.assertIn(digit, output)
        self.assertIn("won't count", output)
        self.assertIn("Skip", self.prompts[-1])
        self.assertEqual(self.opened.count(digit), 1)
        self.assertNotIn("../resource/fast/A-l.wav", self.opened)
        self.assertEqual(callsign.total_callsigns, 0)

    def test_failed_first_replay_has_no_score(self):
        self.missing.add(("../resource/slow/1-m.wav", 2))
        output = self.run_session(["S", "wrong", "q"], ["N1A"])
        self.assertIn("Skip", self.prompts[-1])
        self.assertNotIn("Statistics:", output)
        self.assertEqual(callsign.total_callsigns, 0)
        self.assertEqual(callsign.total_user_guesses, 0)

    def test_quitting_after_a_successful_replay_with_no_completed_calls(self):
        output = self.run_session(["F", "wrong", ""], ["N1A"])
        self.assertNotIn("Statistics:", output)
        self.assertEqual(self.opened.count("../resource/fast/A-l.wav"), 2)

    def test_failed_replay_preserves_only_completed_callsigns(self):
        self.missing.add(("../resource/fast/2-m.wav", 2))
        output = self.run_session(["F", "wrong", "n1a", "wrong", ""], ["N1A", "W2B"])
        self.assertIn("Statistics:", output)
        self.assertNotIn("W2B", output)
        self.assertEqual(callsign.total_callsigns, 1)
        self.assertEqual(callsign.total_user_guesses, 2)
        self.assertEqual(callsign.guesses_per_type_hist["1x1"], {2: 1})
        self.assertEqual(self.opened.count("../resource/fast/N-h.wav"), 2)

    def test_skip_failed_first_play_and_replay_then_keep_scoring(self):
        self.missing.update({("../resource/fast/2-m.wav", 1),
                             ("../resource/fast/3-m.wav", 2)})
        self.run_session(["F", "N1A", "invalid", "s", "wrong", "S", "W4D", ""],
                         ["N1A", "W2B", "K3C", "W4D", "N5E"])
        self.assertEqual(self.opened.count("../resource/fast/2-m.wav"), 1)
        self.assertEqual(self.opened.count("../resource/fast/3-m.wav"), 2)
        guesses = [prompt for prompt in self.prompts if "Callsign?" in prompt]
        self.assertEqual(guesses, ["01 Callsign? ", "02 Callsign? ", "02 Callsign? ", "03 Callsign? "])
        self.assertEqual(callsign.total_callsigns, 2)
        self.assertEqual(callsign.total_user_guesses, 2)
        self.assertEqual(callsign.guesses_per_type_hist["1x1"], {1: 2})

    def test_preview_correct_and_exit_sounds_are_optional(self):
        self.missing.update({("../resource/slow/K-h.wav", 1),
                             ("../resource/correct-1.wav", 1),
                             ("../resource/correct-5.wav", 1)})
        output = self.run_session(["F", "N1A", ""], ["N1A", "W2B"])
        for filename, _ in self.missing:
            self.assertIn(filename, output)
        self.assertEqual(callsign.stats_first_guess_success, 1)
        self.assertEqual(callsign.total_callsigns, 1)

    def test_letter_demo_continues_after_missing_recording(self):
        self.missing.add(("../resource/slow/1-m.wav", 1))
        output = self.run_session(["SL"])
        self.assertIn("../resource/slow/1-m.wav", output)
        self.assertIn("../resource/slow/Z-l.wav", self.opened)

    def test_random_demo_skips_rest_of_incomplete_callsign(self):
        self.missing.add(("../resource/fast/1-m.wav", 1))
        self.run_session(["FC"], ["N1A"] + ["W2B"] * 9)
        self.assertNotIn("../resource/fast/A-l.wav", self.opened)
        self.assertEqual(self.opened.count("../resource/fast/B-l.wav"), 9)
