import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError

from neo4j_adapter import GraphLookupError, Neo4jLookup
from qa import ChatClient, ROOT, SUITE_FILES, answer_turn, load_corpus, prepare_turn


def handler_for(corpus, client, graph_lookup):
    class DemoHandler(BaseHTTPRequestHandler):
        def send_body(self, content, content_type, status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, payload, status=200):
            self.send_body(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
                status,
            )

        def do_GET(self):
            if self.path != "/":
                self.send_error(404)
                return
            self.send_body((ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")

        def do_POST(self):
            if self.path != "/ask":
                self.send_error(404)
                return
            try:
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("请求应使用 JSON")
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16000:
                    raise ValueError("请求大小超出限制")
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError("请求应为 JSON 对象")
                question = payload.get("question")
                history = payload.get("history", [])
                if not isinstance(question, str) or len(question) > 300:
                    raise ValueError("问题应为 300 字以内的文本")
                if not isinstance(history, list) or len(history) > 3 or any(
                    not isinstance(item, str) or len(item) > 300 for item in history
                ):
                    raise ValueError("历史限最近三条用户提问")
                turn = prepare_turn(
                    corpus, question, history, payload.get("mode", "text_graph"),
                    graph_lookup, evidence_layout=payload.get("evidence_layout", "list"),
                )
            except GraphLookupError as error:
                self.send_json({"error": str(error)}, 502)
                return
            except (TypeError, ValueError):
                self.send_json({"error": "请检查问题、历史、证据组和证据格式。"}, 400)
                return

            try:
                result = answer_turn(turn, client)
            except (URLError, TimeoutError, ValueError, TypeError, KeyError, IndexError):
                self.send_json({"error": "模型接口未返回有效结果。请检查模型服务、配置和输出格式。"}, 502)
                return

            self.send_json({
                "backend": "model" if client else "preview",
                "graph_backend": "neo4j" if graph_lookup else "fixture",
                "evidence": turn["evidence"],
                "path_evidence_ids": turn["path_evidence_ids"],
                **result,
            })

    return DemoHandler


def main():
    parser = argparse.ArgumentParser(description="本机管廊证据演示")
    parser.add_argument("--port", type=int, default=9010)
    parser.add_argument("--suite", choices=SUITE_FILES, default="smoke")
    parser.add_argument("--infer", action="store_true", help="调用配置的模型地址")
    parser.add_argument("--neo4j", action="store_true", help="从 Neo4j 查询图谱证据")
    args = parser.parse_args()
    try:
        client = ChatClient.from_env() if args.infer else None
        graph_lookup = Neo4jLookup.from_env(args.suite) if args.neo4j else None
    except (ValueError, GraphLookupError) as error:
        parser.error(str(error))
    handler = handler_for(load_corpus(args.suite), client, graph_lookup)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
