import importlib.util
import pathlib
import struct
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parents[1]
def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "infra/ops" / (name+".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod
rate = load("rate_guard")
collector = load("collector")

class LimitTests(unittest.TestCase):
    def test_exact_rolling_window(self):
        l = rate.RollingLimiter()
        for i in range(10):
            self.assertTrue(l.admit("1.2.3.4","global",10,now=100+i))
        self.assertFalse(l.admit("1.2.3.4","global",10,now=159.9))
        self.assertTrue(l.admit("1.2.3.4","global",10,now=160))
        self.assertFalse(l.admit("1.2.3.4","global",10,now=160.1))
        self.assertTrue(l.admit("1.2.3.5","global",10,now=160.1))
    def test_independent_scopes(self):
        l=rate.RollingLimiter()
        self.assertTrue(l.admit("ip","global",1,100))
        self.assertFalse(l.admit("ip","global",1,101))
        self.assertTrue(l.admit("ip","login",1,101))
    def test_parallel(self):
        l=rate.RollingLimiter()
        with ThreadPoolExecutor(max_workers=20) as pool:
            result=list(pool.map(lambda _:l.admit("ip","global",10,100),range(100)))
        self.assertEqual(sum(result),10)
    def test_bounded_keys(self):
        l=rate.RollingLimiter()
        old=rate.MAX_KEYS
        try:
            rate.MAX_KEYS=2
            self.assertTrue(l.admit("one","g",10,100))
            self.assertTrue(l.admit("two","g",10,100))
            self.assertFalse(l.admit("three","g",10,100))
            self.assertTrue(l.admit("three","g",10,161))
        finally: rate.MAX_KEYS=old

class DockerLogsTests(unittest.TestCase):
    def test_frames(self):
        def frame(s):
            b=s.encode()
            return b"\x01\x00\x00\x00"+struct.pack(">I",len(b))+b
        data=frame("2026-01-01T00:00:00.000000000Z hello\n")+frame("2026-01-01T00:00:01.000000000Z warning\n")
        self.assertEqual(list(collector.docker_lines(data)), [
            "2026-01-01T00:00:00.000000000Z hello",
            "2026-01-01T00:00:01.000000000Z warning"])
    def test_truncated_frame(self):
        self.assertEqual(list(collector.docker_lines(b"\x01\x00\x00\x00\x00\x00\x00\x10short")),[])
if __name__=="__main__": unittest.main()
