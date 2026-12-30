import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from airystrace.live_demo import (OllamaClient, OLLAMA_MODELS, OLLAMA_MODEL, OLLAMA_API,
    build_ollama_request, load_checkpoint, local_settings, run_experiment, main)
from airystrace.suite import build_suite
from test_ollama import response

class MultiModelTests(unittest.TestCase):
    def setUp(self):
        self.case = build_suite()[0]

    def test_allowed_model_requests_have_same_policy_and_tools(self):
        base = build_ollama_request(self.case)
        for tag in OLLAMA_MODELS:
            with self.subTest(tag=tag):
                req = build_ollama_request(self.case, model=tag)
                self.assertEqual(req["model"], tag)
                for key in ("messages", "tools", "options", "stream", "keep_alive"):
                    self.assertEqual(req[key], base[key])
                if tag == OLLAMA_MODEL:
                    self.assertFalse(req["think"])
                else:
                    self.assertNotIn("think", req)
                self.assertEqual(local_settings(OllamaClient(model=tag))["think"],
                                 False if tag == OLLAMA_MODEL else None)

    def test_refuses_unapproved_or_cloud_tag(self):
        for tag in ("unknown:cloud", "qwen3:4b-cloud", ""):
            with self.assertRaises(ValueError):
                OllamaClient(model=tag)
            with self.assertRaises(ValueError):
                build_ollama_request(self.case, model=tag)

    def test_matching_local_model_is_recorded(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(
            response(model="llama3.2:3b")).encode()
        client = OllamaClient(opener, model="llama3.2:3b")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"report.json"
            rows = run_experiment(client, report_path=path, all_cases=True, max_cases=1)
            req = opener.open.call_args.args[0]
            self.assertEqual(req.full_url, OLLAMA_API)
            self.assertEqual(json.loads(req.data)["model"], "llama3.2:3b")
            self.assertFalse(req.has_header("Authorization"))
            self.assertTrue(rows[0]["proposal"]["valid"])
            self.assertEqual(json.loads(path.read_text())["requested_model"], "llama3.2:3b")
            self.assertEqual(load_checkpoint(path, client).data["completed_requests"], 1)
            with self.assertRaises(RuntimeError):
                load_checkpoint(path, OllamaClient(model="mistral:7b"))

    def test_different_or_missing_returned_tag_never_executes(self):
        for returned in ("qwen3:4b", ""):
            opener = MagicMock()
            opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(
                response(model=returned)).encode()
            rows = run_experiment(OllamaClient(opener, model="llama3.2:3b"))
            self.assertFalse(rows[0]["proposal"]["valid"])
            self.assertFalse(rows[0]["proposal"]["diagnostics"]["model_tag_match"])
            for variant in rows[0]["variants"].values():
                self.assertEqual(variant["trace"]["events"], [])
                self.assertEqual(variant["result"]["status"], "INCONCLUSIVE")

    def test_model_selection_rejects_openai_and_existing_local_output(self):
        with patch("sys.argv", ["live_demo", "--provider", "openai", "--ollama-model", "mistral:7b"]):
            with self.assertRaises(SystemExit) as exc:
                main()
            self.assertEqual(exc.exception.code, 2)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"existing.json"
            path.write_text("unchanged", encoding="utf-8")
            with patch("sys.argv", ["live_demo", "--live", "--provider", "ollama",
                                    "--ollama-model", "mistral:7b", "--out", str(path)]):
                with patch("airystrace.live_demo.run_experiment") as run:
                    self.assertEqual(main(), 1)
                    run.assert_not_called()
            self.assertEqual(path.read_text(), "unchanged")
