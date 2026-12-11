import unittest

from pluginhost import _Host


class _Signal:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class _Bridge:
    def __init__(self):
        self.resize_requested = _Signal()


class _Window:
    def setFixedSize(self, *_args):
        raise AssertionError("QWidget não pode ser manipulado pela thread do callback VST")


class _TrackedLock:
    def __init__(self):
        self.entered = 0

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *_args):
        return False


class PluginHostThreadSafetyTests(unittest.TestCase):
    def test_vst_resize_callback_is_queued_instead_of_touching_qwidget(self):
        host = _Host(sock=None, use_qt=True)
        bridge = _Bridge()
        host._resize_bridge = bridge
        host.windows[4] = _Window()

        host._resize(4, 900, 520)

        self.assertEqual(bridge.resize_requested.calls, [(4, 900, 520)])

    def test_plugin_state_query_is_serialized_with_audio_processing(self):
        class Plugin:
            def get_state(self):
                return "state"

        host = _Host(sock=None, use_qt=False)
        lock = _TrackedLock()
        host.proc_lock = lock
        result = host._state_of({"plugin": Plugin(), "kind": "VST2"})

        self.assertEqual(result, "state")
        self.assertEqual(lock.entered, 1)

    def test_editor_idle_is_serialized_with_audio_processing(self):
        class Plugin:
            def __init__(self):
                self.calls = 0

            def idle(self):
                self.calls += 1

        host = _Host(sock=None, use_qt=False)
        lock = _TrackedLock()
        plugin = Plugin()
        host.proc_lock = lock
        host.entries = {1: {"plugin": plugin}}
        host.windows = {1: object()}

        host.idle_editors()

        self.assertEqual(plugin.calls, 1)
        self.assertEqual(lock.entered, 1)


if __name__ == "__main__":
    unittest.main()
