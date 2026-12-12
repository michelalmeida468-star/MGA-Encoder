import os
import tempfile
import unittest
from unittest.mock import patch

import vstchain


class StationMgaProcessorDedupTests(unittest.TestCase):
    def test_same_bundled_mga_vst2_path_is_loaded_only_once(self):
        with tempfile.TemporaryDirectory() as folder:
            dll = os.path.join(folder, "MGA Processador.dll")
            with open(dll, "wb") as stream:
                stream.write(b"test")

            chain = vstchain.VstChain()
            chain._alive = True
            chain._ensure_host = lambda: None
            chain._sync = lambda: None
            requests = []

            def load_request(command, timeout=30.0):
                requests.append(command)
                return {
                    "ok": True,
                    "id": len(requests),
                    "name": "MGA Processador",
                    "kind": "VST2",
                    "has_editor": True,
                    "state": "saved-state",
                }

            chain._request = load_request
            with patch.object(vstchain, "pe_machine", return_value="x64"):
                chain.add(dll, True, "first-state")
                chain.add(os.path.join(folder, ".", "MGA Processador.dll"), True, "duplicate-state")

            self.assertEqual(len(requests), 1)
            self.assertEqual(len(chain.items), 1)
            self.assertEqual(chain.items[0]["name"], "MGA Processador")


if __name__ == "__main__":
    unittest.main()
