"""Ollama 같이 켜기·데우기 (진짜 Ollama 없이 가짜 서버로)."""
import http.server
import threading
import time
import unittest
from unittest import mock

from karen import ollama
from karen.router import OllamaRouter


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply()

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append(body)
        if b"num_predict\": 1}" in body:  # 데우기는 오래 걸림
            time.sleep(self.server.slow)
        self.reply()

    def reply(self):
        try:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"message": {"content": "ok"}}')
        except OSError:
            pass

    def log_message(self, *a):
        pass


class Ollama(unittest.TestCase):
    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.seen, self.srv.slow = [], 0
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def wait(self, cond):
        end = time.time() + 3
        while not cond() and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(cond())

    def test_running_server_is_left_alone(self):
        with mock.patch.object(ollama.subprocess, "Popen") as p:
            self.assertTrue(ollama.ensure(self.url))
        p.assert_not_called()

    def test_remote_is_never_started(self):
        with mock.patch.object(ollama, "alive", lambda *a: False), mock.patch.object(ollama.subprocess, "Popen") as p:
            self.assertFalse(ollama.ensure("http://10.0.0.1:11434"))
        p.assert_not_called()

    def test_env(self):
        with mock.patch.object(ollama, "_user_env", lambda: {"OLLAMA_KV_CACHE_TYPE": "f16"}):
            e = ollama.build_env("http://localhost:11434")
        self.assertEqual((e["OLLAMA_IGPU_ENABLE"], e["OLLAMA_KV_CACHE_TYPE"], e["OLLAMA_HOST"]), ("1", "f16", "127.0.0.1:11434"))

    def test_warm_then_skip_while_fresh(self):
        r = OllamaRouter("m", self.url)
        r.warm()
        self.wait(lambda: r.warmer.last > 0 and not r.warmer._running)
        r.warm()
        time.sleep(0.2)
        self.assertEqual(len(self.srv.seen), 1)

    def test_real_request_cuts_warming(self):
        self.srv.slow = 5
        r = OllamaRouter("m", self.url)
        r.warm()
        self.wait(lambda: self.srv.seen)
        t0 = time.time()
        self.assertEqual(r._post("/api/chat", {})[0], 200)
        self.wait(lambda: not r.warmer._running)  # 5초를 안 기다리고 데우기가 끝남
        self.assertLess(time.time() - t0, 3)

    def test_starts_when_down(self):
        r = OllamaRouter("m", self.url)
        with mock.patch.object(r, "_post_once", side_effect=[ConnectionRefusedError(), (200, "{}")]), \
                mock.patch.object(ollama, "ensure", return_value=True) as e:
            self.assertEqual(r._post("/x", {})[0], 200)
        e.assert_called_once()

    def test_error_when_cannot_start(self):
        r = OllamaRouter("m", self.url)
        with mock.patch.object(r, "_post_once", side_effect=ConnectionRefusedError()), \
                mock.patch.object(ollama, "ensure", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "Ollama에 연결할 수 없"):
                r._post("/x", {})
