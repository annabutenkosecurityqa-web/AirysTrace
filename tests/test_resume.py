import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock
from urllib import error
from airystrace.live_demo import (OllamaClient, OllamaTransportError, load_checkpoint,
                                  run_experiment, OLLAMA_MODEL, OLLAMA_TIMEOUT)
from test_full_experiment import ReferenceClient
from airystrace.suite import build_suite

class ResumeTests(unittest.TestCase):
    def make_partial(self,path):
        client=ReferenceClient(fail_at=8)
        with self.assertRaises(RuntimeError):
            run_experiment(client,report_path=path,all_cases=True)
        return path.read_bytes()
    def test_resume_exact_suffix_and_keep_original(self):
        with tempfile.TemporaryDirectory() as d:
            old=Path(d)/"old.json"; new=Path(d)/"new.json"
            original=self.make_partial(old)
            client=ReferenceClient()
            cp=load_checkpoint(old,client)
            results=run_experiment(client,report_path=new,checkpoint=cp)
            data=json.loads(new.read_text())
            self.assertEqual(len(client.calls),23)
            self.assertEqual(client.calls,[c.id for c in build_suite()][7:])
            self.assertEqual(results[:7],cp.data["results"])
            self.assertEqual(data["run_id"],cp.data["run_id"])
            self.assertEqual(data["segments"][-1]["source_checkpoint_sha256"],cp.sha256)
            self.assertEqual(data["run_status"],"completed")
            self.assertEqual(old.read_bytes(),original)
            self.assertEqual(data["completed_requests"],30)
    def test_pause_resume_and_forbid_reusing_destination(self):
        with tempfile.TemporaryDirectory() as d:
            old=Path(d)/"old.json"; new=Path(d)/"new.json"
            run_experiment(ReferenceClient(),report_path=old,all_cases=True,max_cases=5)
            cp=load_checkpoint(old,ReferenceClient())
            self.assertEqual(cp.data["run_status"],"paused")
            with self.assertRaises(RuntimeError):
                run_experiment(ReferenceClient(),report_path=old,checkpoint=cp)
            client=ReferenceClient()
            run_experiment(client,report_path=new,checkpoint=cp,max_cases=2)
            self.assertEqual(len(client.calls),2)
            cp2=load_checkpoint(new,ReferenceClient())
            self.assertEqual(cp2.data["completed_requests"],7)
            self.assertEqual(cp2.data["run_status"],"paused")
    def test_reject_modified_verdict_and_wrong_settings(self):
        with tempfile.TemporaryDirectory() as d:
            old=Path(d)/"old.json"; self.make_partial(old)
            data=json.loads(old.read_text())
            data["results"][0]["variants"]["baseline"]["result"]["status"]="FAIL"
            old.write_text(json.dumps(data))
            with self.assertRaises(RuntimeError):
                load_checkpoint(old,ReferenceClient())
            self.make_partial(old)
            client=ReferenceClient();client.max_tokens=256
            with self.assertRaises(RuntimeError):
                load_checkpoint(old,client)
    def test_transport_timeout_and_json_failures_are_distinct(self):
        case=build_suite()[0]
        opener=MagicMock()
        opener.open.side_effect=error.URLError(TimeoutError())
        with self.assertRaises(OllamaTransportError) as caught:
            OllamaClient(opener).propose(case)
        self.assertEqual(caught.exception.code,"timeout")
        self.assertEqual(opener.open.call_args.kwargs["timeout"],OLLAMA_TIMEOUT)
        self.assertEqual(opener.open.call_count,1)
        opener=MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value=b'not JSON'
        with self.assertRaises(OllamaTransportError) as caught:
            OllamaClient(opener).propose(case)
        self.assertEqual(caught.exception.code,"invalid_json")
