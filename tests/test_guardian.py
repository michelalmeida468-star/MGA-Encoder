"""Vigia: reinício automático depois de queda, travamento ou encerramento forçado."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import guardian  # noqa: E402


class FakeClock:
    def __init__(self, start=1_000_000.0):
        self.now = start
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeSystem:
    """Processos simulados: cada PID morre quando o roteiro diz; `wait` avança o relógio como a espera real."""

    def __init__(self, clock, script, alive_others=()):
        self.clock, self.script, self.killed, self.spawned = clock, list(script), [], []
        self.alive_others, self.next_pid = set(alive_others), 5000

    def wait(self, pid, timeout):
        if not self.script:
            raise RuntimeError("fim do roteiro do teste")     # evita laço infinito se o vigia não parar
        if self.script[0][0] <= self.clock.now - 1_000_000.0:
            _, code = self.script.pop(0)
            return True, code
        self.clock.now += timeout
        return False, None

    def alive(self, pid):
        return pid in self.alive_others

    def kill(self, pid):
        self.killed.append(pid)
        self.script.insert(0, (0, 1))                      # "Encerrar tarefa": código 1

    def spawn(self, cmd):
        self.spawned.append(cmd)
        self.next_pid += 1
        return self.next_pid

    def memory(self, pid):
        return 300.0, 1500.0, 4000.0


def make(tmp, script, relaunch=None, **kw):
    clock = FakeClock()
    system = FakeSystem(clock, script, **kw)
    g = guardian.Guardian(tmp, 4242, ["--minimized"], system=system, clock=clock.time, sleep=clock.sleep,
                          relaunch=relaunch or (lambda code: system.spawn(["app", f"--restarted={code}"])))
    return g, system, clock


class GuardianLogicTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.files = guardian.Files(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_exit_is_not_restarted(self):
        g, system, _ = make(self.dir, [(10, 0)])
        guardian.mark_clean_exit(self.dir, pid=4242)
        g.run()
        self.assertEqual(system.spawned, [])
        self.assertFalse(self.files.clean.exists())

    def test_abort_is_restarted_and_the_new_process_is_followed(self):
        g, system, clock = make(self.dir, [(10, 3), (60, 0)])
        orig = g._relaunch

        def relaunch(code):
            pid = orig(code)
            guardian.mark_clean_exit(self.dir, pid=pid)         # o novo programa fecha de propósito mais tarde
            return pid
        g._relaunch = relaunch
        g.run()
        self.assertEqual(len(system.spawned), 1)
        self.assertEqual(system.spawned[0], ["app", "--restarted=3"])
        self.assertEqual(clock.sleeps, [3])                    # primeira queda: espera curta
        text = self.files.log.read_text(encoding="utf-8")
        self.assertIn("código 3 (0x00000003)", text)
        self.assertIn("Programa reiniciado", text)

    def test_delay_grows_with_repeated_crashes_and_resets_later(self):
        g, system, clock = make(self.dir, [(10, 3)] * 8)
        pids = iter(range(6000, 6100))
        g._relaunch = lambda code: next(pids)
        try:
            g.run()
        except RuntimeError:                                   # fim do roteiro do teste
            pass
        self.assertEqual(clock.sleeps[:7], [3, 10, 30, 60, 120, 300, 300])   # cresce e fica em 5 min, sem desistir
        g.restarts = [clock.now - guardian.RESTART_WINDOW_S - 1]               # a queda antiga já saiu da janela
        self.assertEqual(g._next_delay(), 3)

    def test_exit_code_zero_without_mark_is_not_restarted(self):
        g, system, _ = make(self.dir, [(10, 0)])
        g.run()
        self.assertEqual(system.spawned, [])
        self.assertIn("não será reiniciado", self.files.log.read_text(encoding="utf-8"))

    def test_hung_interface_is_killed(self):
        g, system, clock = make(self.dir, [])
        g.started_at = clock.now - 1000
        self.files.heartbeat.write_text("x")
        os.utime(self.files.heartbeat, (clock.now - 200, clock.now - 200))    # último batimento: há 200 s
        g._while_alive()
        self.assertEqual(system.killed, [4242])
        self.assertIn("Interface sem responder", self.files.log.read_text(encoding="utf-8"))

    def test_fresh_heartbeat_is_not_a_hang(self):
        g, system, clock = make(self.dir, [])
        g.started_at = clock.now - 1000
        self.files.heartbeat.write_text("x")
        os.utime(self.files.heartbeat, (clock.now - 20, clock.now - 20))
        g._while_alive()
        self.assertEqual(system.killed, [])

    def test_after_a_hang_kill_the_program_is_relaunched(self):
        g, system, clock = make(self.dir, [(10, 1)])
        g._hang_kill = True
        g._relaunch = lambda code: (self.assertEqual(code, "travado"), guardian.mark_clean_exit(self.dir, pid=7001), 7001)[2]
        g.script = None
        system.script.append((20, 0))
        g.run()
        self.assertIn("Interface travada", self.files.log.read_text(encoding="utf-8"))

    def test_computer_sleep_does_not_look_like_a_hang(self):
        g, system, clock = make(self.dir, [(10_000, 0)])
        g.started_at = clock.now
        self.files.heartbeat.write_text("x")
        os.utime(self.files.heartbeat, (clock.now, clock.now))
        clock.now += 3 * 3600                                                  # computador dormiu 3 h
        g._while_alive()
        self.assertEqual(system.killed, [])

    def test_follows_a_new_instance_started_meanwhile(self):
        g, system, _ = make(self.dir, [(10, 3)], alive_others={8888})
        self.files.app_pid.write_text("8888")
        g._relaunch = lambda code: self.fail("não deveria iniciar outra cópia")
        g.system.script.append((20, 0))                                        # a cópia 8888 depois fecha
        guardian.mark_clean_exit(self.dir, pid=8888)
        g.run()
        self.assertEqual(system.spawned, [])
        self.assertEqual(g.pid, 8888)

    def test_guardian_running_flag_uses_file_age(self):
        self.assertFalse(guardian.guardian_running(self.dir))
        self.files.guardian_pid.write_text("1")
        self.assertTrue(guardian.guardian_running(self.dir))
        old = time.time() - 60
        os.utime(self.files.guardian_pid, (old, old))
        self.assertFalse(guardian.guardian_running(self.dir))

    def test_failed_relaunch_is_retried(self):
        g, system, clock = make(self.dir, [(10, 3), (10, 3), (10, 3), (30, 0)])
        attempts = []

        def relaunch(code):
            attempts.append(code)
            if len(attempts) < 3:
                raise OSError("sem memória")
            guardian.mark_clean_exit(self.dir, pid=9001)
            return 9001
        g._relaunch = relaunch
        g.run()
        self.assertEqual(len(attempts), 3)


class RealProcessTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "usa /proc e os.kill")
    def test_real_crash_is_detected_and_app_relaunched(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            marker = Path(tmp) / "relancado.txt"
            app = guardian.SystemApi().spawn([sys.executable, "-c", "import os,time; time.sleep(1); os._exit(3)"])
            relaunch_cmd = [sys.executable, "-c",
                            f"import pathlib,sys; pathlib.Path({str(marker)!r}).write_text(' '.join(sys.argv[1:]))"]
            old = guardian.RESTART_DELAYS
            guardian.RESTART_DELAYS = (0.2,)
            try:
                g = guardian.Guardian(tmp, app, ["--minimized"], relaunch=lambda code: relaunch_cmd + [f"--restarted={code}"])
                stop = time.time() + 15
                import threading
                t = threading.Thread(target=g.run, daemon=True)
                t.start()
                while not marker.exists() and time.time() < stop:
                    time.sleep(0.1)
                self.assertTrue(marker.exists(), "o programa não foi reiniciado")
                self.assertIn("--restarted=", marker.read_text())
                self.assertIn("ncerramento inesperado", (Path(tmp) / "vigia.log").read_text(encoding="utf-8"))
            finally:
                guardian.RESTART_DELAYS = old


if __name__ == "__main__":
    unittest.main()
