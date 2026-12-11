import unittest
from types import SimpleNamespace

from app_gui import DestDialog, _station_vst_configs_equal


class _PluginList:
    def currentRow(self):
        return 1


class _Chain:
    def __init__(self):
        self.items = [
            {"path": "a.dll", "enabled": True, "state": "A", "has_editor": True},
            {"path": "b.dll", "enabled": True, "state": "B", "has_editor": True},
        ]
        self.opened = []

    def show_editor(self, row):
        self.opened.append(row)

    def to_config(self, refresh=False):
        return [
            {"path": item["path"], "enabled": item["enabled"], "state": item["state"]}
            for item in self.items
        ]


class StationVstDialogBehaviorTests(unittest.TestCase):
    def test_double_click_opens_selected_plugin_editor_as_background_job(self):
        chain = _Chain()
        jobs = []
        dialog = SimpleNamespace(
            station_vst_list=_PluginList(),
            station_vst_chain=chain,
            _run_station_vst_job=lambda operation, description: jobs.append((operation, description)),
        )

        DestDialog._station_vst_item_double_clicked(dialog, object())

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0][1], "abrindo a janela do plugin")
        jobs[0][0]()
        self.assertEqual(chain.opened, [1])

    def test_unchanged_shared_chain_does_not_get_recreated_on_dialog_close(self):
        chain = _Chain()
        original = chain.to_config()
        dialog = SimpleNamespace(
            _station_vst_cleanup_started=False,
            _station_vst_busy=False,
            _station_vst_chain_shared=True,
            station_vst_chain=chain,
            _station_vst_original_config=original,
        )

        DestDialog._queue_station_vst_cleanup(dialog)

        self.assertTrue(dialog._station_vst_cleanup_started)
        self.assertEqual(chain.to_config(), original)

    def test_changed_shared_chain_is_not_closed_when_settings_dialog_closes(self):
        chain = _Chain()
        original = chain.to_config()
        chain.items[0]["enabled"] = False
        dialog = SimpleNamespace(
            _station_vst_cleanup_started=False,
            _station_vst_cleanup_pending=False,
            _station_vst_chain_shared=True,
            station_vst_chain=chain,
        )

        DestDialog._queue_station_vst_cleanup(dialog)

        self.assertTrue(dialog._station_vst_cleanup_started)
        self.assertFalse(dialog._station_vst_cleanup_pending)
        self.assertFalse(chain.items[0]["enabled"])
        self.assertEqual(chain.to_config()[1:], original[1:])

    def test_changed_chain_is_not_considered_unchanged(self):
        original = [{"path": "a.dll", "enabled": True, "state": "A"}]
        changed = [{"path": "a.dll", "enabled": False, "state": "A"}]
        self.assertTrue(_station_vst_configs_equal(original, list(original)))
        self.assertFalse(_station_vst_configs_equal(original, changed))

    def test_plugin_order_and_state_are_part_of_persisted_configuration(self):
        first = [
            {"path": "a.dll", "enabled": True, "state": "A"},
            {"path": "b.dll", "enabled": True, "state": "B"},
        ]
        reordered = list(reversed(first))
        changed_state = [
            {"path": "a.dll", "enabled": True, "state": "changed"},
            {"path": "b.dll", "enabled": True, "state": "B"},
        ]
        self.assertFalse(_station_vst_configs_equal(first, reordered))
        self.assertFalse(_station_vst_configs_equal(first, changed_state))


if __name__ == "__main__":
    unittest.main()
