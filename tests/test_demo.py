import json
import unittest
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock

from demo import handler_for
from qa import load_corpus, retrieve_graph


class DemoTests(unittest.TestCase):
    def test_page_can_send_graph_evidence_as_a_path(self):
        corpus = load_corpus("benchmark")
        graph_lookup = Mock(side_effect=lambda entities, hops: retrieve_graph(entities, corpus["facts"], hops))
        model = Mock()
        model.answer.return_value = {
            "status": "answered", "answer": "R-04", "citations": ["KG-12", "KG-16"],
        }

        with ThreadingHTTPServer(("127.0.0.1", 0), handler_for(corpus, model, graph_lookup)) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            url = f"http://127.0.0.1:{server.server_port}"

            def ask(**body):
                request = Request(
                    url + "/ask", data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request, timeout=5) as response:
                    return json.load(response)

            try:
                with urlopen(url, timeout=5) as response:
                    html = response.read().decode("utf-8")
                self.assertIn('<option value="path">关系链</option>', html)

                listing = ask(question="P-05 用哪张表？")
                chain = ask(question="P-05 用哪张表？", evidence_layout="path")
                self.assertEqual(listing["evidence"], chain["evidence"])
                self.assertEqual(listing["path_evidence_ids"], [])
                self.assertEqual(chain["path_evidence_ids"], ["KG-12", "KG-16"])
                self.assertEqual(chain["graph_backend"], "neo4j")
                self.assertIn("设备 P-05 → 区域 C 区 → 表单 R-04", model.answer.call_args.args[0]["messages"][1]["content"])

                result = ask(question="巡检设备在哪个区？", evidence_layout="path")
                self.assertEqual(result["reply_source"], "clarification")
                self.assertEqual(model.answer.call_count, 2)
                self.assertEqual(graph_lookup.call_count, 2)

                with self.assertRaises(HTTPError) as error:
                    ask(question="P-05 用哪张表？", evidence_layout="unsupported")
                self.assertEqual(error.exception.code, 400)
            finally:
                server.shutdown()
                worker.join(timeout=5)
