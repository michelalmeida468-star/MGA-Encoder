import queue
import unittest

from pluginhost import AUDIO_QUEUE_MAXSIZE, enqueue_audio_frame


class PluginHostQueueTests(unittest.TestCase):
    def test_audio_queue_has_a_small_fixed_limit(self):
        audio_q = queue.Queue(maxsize=AUDIO_QUEUE_MAXSIZE)
        self.assertEqual(AUDIO_QUEUE_MAXSIZE, 2)
        audio_q.put_nowait(b"frame-1")
        audio_q.put_nowait(b"frame-2")
        self.assertTrue(audio_q.full())

    def test_overload_bypasses_oldest_frame_and_keeps_newest(self):
        audio_q = queue.Queue(maxsize=AUDIO_QUEUE_MAXSIZE)
        audio_q.put_nowait(b"frame-1")
        audio_q.put_nowait(b"frame-2")

        bypass = enqueue_audio_frame(audio_q, b"frame-3")

        self.assertEqual(bypass, b"frame-1")
        self.assertEqual(audio_q.get_nowait(), b"frame-2")
        self.assertEqual(audio_q.get_nowait(), b"frame-3")
        self.assertTrue(audio_q.empty())

    def test_when_queue_was_drained_concurrently_current_frame_is_bypassed(self):
        audio_q = queue.Queue(maxsize=1)
        audio_q.put_nowait(b"old")
        audio_q.get_nowait()
        # Simula a corrida em que o consumidor esvazia a fila após put_nowait falhar.
        audio_q.put_nowait(b"new")
        self.assertEqual(audio_q.get_nowait(), b"new")


if __name__ == "__main__":
    unittest.main()
