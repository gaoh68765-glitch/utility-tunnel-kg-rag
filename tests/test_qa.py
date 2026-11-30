import io
import json
import unittest
from unittest.mock import Mock, patch

from compare_preview import compare_reports
from export_neo4j import cypher_for
from neo4j_adapter import GRAPH_DATASETS, GRAPH_QUERIES, GRAPH_QUERY, Neo4jLookup

from qa import ChatClient, ModelResponseError, answer_turn, load_corpus, load_json, mentions, prepare_turn, preview


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.corpus = load_json("corpus.json")

    def test_evidence_chain_preserves_retrieved_ids_and_links_relations(self):
        corpus = load_corpus("benchmark")
        question = "P-08 的表单归档在哪里？"
        listing = prepare_turn(corpus, question)
        chain = prepare_turn(corpus, question, evidence_layout="path")

        self.assertEqual(chain["evidence"], listing["evidence"])
        self.assertEqual(chain["path_evidence_ids"], ["KG-15", "KG-17", "KG-24"])
        self.assertEqual(chain["messages"][0], listing["messages"][0])
        prompt = chain["messages"][1]["content"]
        self.assertIn("设备 P-08 → 区域 D 区 → 表单 R-05 → 档案夹 演示档案夹 D", prompt)
        self.assertIn("R-05 归档于 演示档案夹 D（证据编号 KG-24）", prompt)
        for evidence in chain["evidence"]:
            self.assertEqual(prompt.count(evidence["id"]), 1)

    def test_evidence_chain_falls_back_for_incomplete_or_ambiguous_paths(self):
        corpus = load_corpus("benchmark")
        corpus["facts"] = [fact for fact in corpus["facts"] if fact["id"] != "KG-24"]
        for question in ("P-08 的表单归档在哪里？", "P-04 和 P-08 用哪张表？", "P-08 在哪？"):
            with self.subTest(question=question):
                listing = prepare_turn(corpus, question)
                chain = prepare_turn(corpus, question, evidence_layout="path")
                self.assertEqual(chain["path_evidence_ids"], [])
                self.assertEqual(chain["messages"], listing["messages"])

    def test_graph_group_keeps_text_and_adds_graph(self):
        question = "P-01 用哪张表？"
        none, text, graph = [
            prepare_turn(self.corpus, question, mode=mode)
            for mode in ("none", "text", "text_graph")
        ]
        self.assertEqual(none["evidence"], [])
        self.assertTrue(text["evidence"])
        self.assertEqual(text["evidence"], graph["evidence"][:len(text["evidence"])])
        self.assertTrue({"KG-01", "KG-04"} <= {item["id"] for item in graph["evidence"]})
        for turn in (text, graph):
            self.assertEqual(turn["messages"][0], none["messages"][0])
            self.assertEqual(
                turn["messages"][1]["content"].split("\n\n证据\n")[0],
                none["messages"][1]["content"].split("\n\n证据\n")[0],
            )

    def test_followup_uses_only_the_supplied_session(self):
        question = "那台设备用哪张表？"
        first = prepare_turn(self.corpus, question, ["P-01 位于哪里？"])
        second = prepare_turn(self.corpus, question, ["P-02 位于哪里？"])
        fresh = prepare_turn(self.corpus, question)
        self.assertEqual(first["entities"], ["P-01"])
        self.assertEqual(second["entities"], ["P-02"])
        self.assertEqual(fresh["evidence"], [])
        self.assertEqual(preview(fresh)["status"], "clarify")

    def test_long_alias_takes_precedence_without_losing_distinct_mentions(self):
        aliases = {
            "P-70": ["温度探头", "现场探头"],
            "P-71": ["温度探头备用", "现场探头"],
        }
        self.assertEqual(mentions("温度探头备用用哪张表？", aliases), ["P-71"])
        self.assertEqual(mentions("比较温度探头和温度探头备用", aliases), ["P-70", "P-71"])
        self.assertEqual(mentions("现场探头需要登记吗？", aliases), ["P-70", "P-71"])

    def test_device_switch_ignores_explicitly_excluded_target(self):
        corpus = {"aliases": {}, "documents": [], "facts": []}
        current = "改为查询 p-71，不要查 P-70。"
        turn = prepare_turn(corpus, current, ["先查 P-70。"])
        next_turn = prepare_turn(corpus, "那台设备在哪？", ["先查 P-70。", current])
        self.assertEqual(turn["entities"], ["P-71"])
        self.assertEqual(next_turn["entities"], ["P-71"])
        self.assertFalse(next_turn["needs_clarification"])
        self.assertEqual(mentions("比较 P-70 和 P-71", {}), ["P-70", "P-71"])

    def test_implicit_group_question_reads_the_latest_device(self):
        corpus = {
            "aliases": {}, "documents": [], "facts": [
                {"id": "T-1", "subject": "P-70", "relation": "位于", "object": "北区"},
                {"id": "T-2", "subject": "P-70", "relation": "归属", "object": "甲组"},
            ],
        }
        turn = prepare_turn(corpus, "那由哪支班组管理？", ["查一下 P-70 的位置。"])
        self.assertEqual(turn["entities"], ["P-70"])
        self.assertEqual(turn["max_graph_hops"], 1)
        self.assertEqual([item["id"] for item in turn["evidence"]], ["T-2"])

    def test_implicit_group_question_clarifies_ambiguous_or_stale_context(self):
        for history in (
            [],
            ["比较 P-70 和 P-71。"],
            ["查 P-70。", "访客在哪里签到？"],
            ["查 P-70。", "R-70 的归档在哪？"],
        ):
            with self.subTest(history=history):
                turn = prepare_turn(self.corpus, "负责班组是哪个？", history)
                self.assertEqual(preview(turn)["status"], "clarify")
                self.assertEqual(turn["evidence"], [])

    def test_explicit_topic_does_not_inherit_device_for_group_query(self):
        turn = prepare_turn(self.corpus, "访客由哪个小组负责？", ["查 P-70。"])
        self.assertEqual(turn["entities"], [])
        self.assertFalse(turn["needs_clarification"])

    def test_device_ambiguity_skips_retrieval_and_model_calls(self):
        graph_lookup = Mock(side_effect=AssertionError("should not query graph"))
        client = Mock()
        client.answer.side_effect = AssertionError("should not call model")
        for question, history in (
            ("排水设备位于哪个区域？", []),
            ("这台设备用哪张表？", ["比较 P-01 和 P-02。"]),
        ):
            with self.subTest(question=question):
                turn = prepare_turn(self.corpus, question, history, graph_lookup=graph_lookup)
                reply = answer_turn(turn, client)
                self.assertEqual(turn["evidence"], [])
                self.assertEqual(reply["status"], "clarify")
                self.assertIn("设备编号", reply["answer"])
                self.assertEqual(reply["reply_source"], "clarification")
                self.assertEqual(reply["citations"], [])
        graph_lookup.assert_not_called()
        client.answer.assert_not_called()

    def test_known_context_and_missing_data_still_reach_the_model(self):
        client = Mock()
        known = prepare_turn(self.corpus, "这台设备用哪张表？", ["先看 P-01。"])
        client.answer.return_value = {"status": "answered", "answer": "R-02"}
        self.assertEqual(known["entities"], ["P-01"])
        self.assertEqual(answer_turn(known, client)["reply_source"], "model")
        client.answer.assert_called_once_with(known)

        unknown = prepare_turn(self.corpus, "P-99 的采购日期是哪天？")
        client.answer.return_value = {"status": "insufficient", "answer": "无法确认"}
        self.assertEqual(unknown["entities"], ["P-99"])
        self.assertEqual(answer_turn(unknown, client)["status"], "insufficient")
        self.assertEqual(client.answer.call_count, 2)

    def test_ambiguous_device_requires_clarification(self):
        turn = prepare_turn(self.corpus, "那台用哪张表？", ["P-01 或 P-02 在哪？"])
        self.assertTrue(turn["needs_clarification"])
        self.assertEqual(turn["evidence"], [])

    def test_all_annotated_examples_have_expected_graph_group_sources(self):
        for case in load_json("eval_cases.json"):
            with self.subTest(case=case["id"]):
                turn = prepare_turn(self.corpus, case["turns"][-1], case["turns"][:-1])
                ids = {item["id"] for item in turn["evidence"]}
                self.assertLessEqual(set(case["evidence_ids"]), ids)
                if case["status"] != "answered":
                    self.assertEqual(preview(turn)["status"], case["status"])

    def test_neo4j_lookups_are_scoped_to_graph_mode_and_demo_dataset(self):
        graph = Mock()
        graph.run.return_value.data.return_value = self.corpus["facts"][:1]
        lookup = Neo4jLookup(graph)
        for mode in ("none", "text"):
            prepare_turn(self.corpus, "P-01 在哪里？", mode=mode, graph_lookup=lookup)
        graph.run.assert_not_called()
        result = prepare_turn(self.corpus, "P-01 在哪里？", graph_lookup=lookup)
        self.assertIn("KG-01", {item["id"] for item in result["evidence"]})
        graph.run.assert_called_once_with(
            GRAPH_QUERY, {"dataset": "utility_tunnel_demo", "entities": ["P-01"]}
        )

    def test_archive_uses_only_expected_relationship_path(self):
        facts = [
            {"id": "T-1", "subject": "P-70", "relation": "位于", "object": "北区"},
            {"id": "T-2", "subject": "P-70", "relation": "归属", "object": "甲组"},
            {"id": "T-3", "subject": "北区", "relation": "使用表单", "object": "R-70"},
            {"id": "T-4", "subject": "R-70", "relation": "归档于", "object": "夹甲"},
            {"id": "T-5", "subject": "甲组", "relation": "归档于", "object": "夹乙"},
        ]
        corpus = {"aliases": {}, "documents": [], "facts": facts}
        cases = [
            ("P-70 的表归档在哪里？", [], 3, ["T-1", "T-3", "T-4"]),
            ("它的表放哪个档案夹？", ["查看 P-70"], 3, ["T-1", "T-3", "T-4"]),
            ("R-70 的归档位置是哪里？", [], 1, ["T-4"]),
            ("P-70 用哪张表？", [], 2, ["T-1", "T-2", "T-3", "T-5"]),
            ("P-70 在哪个区域？", [], 2, ["T-1", "T-2", "T-3", "T-5"]),
        ]
        for question, history, hops, expected in cases:
            with self.subTest(question=question):
                turn = prepare_turn(corpus, question, history)
                self.assertEqual(turn["max_graph_hops"], hops)
                self.assertEqual([item["id"] for item in turn["evidence"]], expected)

    def test_preview_comparison_checks_protocol_and_evidence_order(self):
        corpus = load_corpus()
        turn = prepare_turn(corpus, "P-01 用哪张表？")
        row = {
            "case_id": "test", "mode": "text_graph", "status": "retrieved",
            "resolved_entities": turn["entities"], "max_graph_hops": turn["max_graph_hops"],
            "retrieved_evidence": turn["evidence"],
        }
        protocol = {"backend": "preview", "suite": "smoke", "cases_sha256": "a",
                    "corpus_sha256": "b", "runs": 1}
        fixture = {"summary": dict(protocol, graph_backend="fixture"), "results": [row]}
        database = {"summary": dict(protocol, graph_backend="neo4j"), "results": [dict(row)]}
        self.assertEqual(compare_reports(fixture, database)["matching_rows"], 1)

        database["results"][0]["retrieved_evidence"] = list(reversed(turn["evidence"]))
        self.assertEqual(compare_reports(fixture, database)["differences"][0]["fields"],
                         ["retrieved_evidence"])
        database["summary"]["corpus_sha256"] = "other"
        with self.assertRaisesRegex(ValueError, "corpus_sha256"):
            compare_reports(fixture, database)

    def test_neo4j_hop_limit_matches_question_type(self):
        graph = Mock()
        graph.run.return_value.data.return_value = []
        lookup = Neo4jLookup(graph)
        for question, entities, hops in (
            ("P-70 的表归档到哪里？", ["P-70"], 3),
            ("R-70 归档到哪里？", ["R-70"], 1),
            ("P-70 用哪张表？", ["P-70"], 2),
        ):
            with self.subTest(question=question):
                prepare_turn(self.corpus, question, graph_lookup=lookup)
                self.assertEqual(graph.run.call_args.args, (
                    GRAPH_QUERIES[hops], {"dataset": "utility_tunnel_demo", "entities": entities}
                ))

    def test_benchmark_labels_reference_unique_valid_evidence(self):
        corpus = load_corpus("benchmark")
        cases = load_json("benchmark_cases.json")
        source_ids = [item["id"] for kind in ("documents", "facts") for item in corpus[kind]]
        known_ids = set(source_ids)
        self.assertEqual(len(known_ids), len(source_ids))
        self.assertEqual(len({case["id"] for case in cases}), 50)
        self.assertEqual(len({tuple(case["turns"]) for case in cases}), len(cases))
        for case in cases:
            with self.subTest(case=case["id"]):
                expected = set(case["evidence_ids"])
                distractors = set(case.get("distractor_ids", []))
                self.assertLessEqual(expected | distractors, known_ids)
                self.assertFalse(expected & distractors)
                self.assertEqual(case["status"] == "answered", bool(expected and case["facts"]))

    def test_benchmark_export_uses_the_same_neo4j_dataset_as_lookup(self):
        graph = Mock()
        lookup = Neo4jLookup(graph, suite="benchmark")
        lookup(["P-05"])
        dataset = GRAPH_DATASETS["benchmark"]
        graph.run.assert_called_once_with(GRAPH_QUERY, {"dataset": dataset, "entities": ["P-05"]})
        statements = list(cypher_for(load_corpus("benchmark")["facts"], "benchmark"))
        self.assertEqual(len(statements), 26)
        for statement in statements:
            self.assertIn(f'dataset: "{dataset}"', statement)
            self.assertNotIn(GRAPH_DATASETS["smoke"], statement)

    def test_model_client_validates_citation_ids(self):
        model_output = {"status": "answered", "answer": "位于 A 区", "citations": ["KG-01", "KG-99"]}
        response = {"choices": [{"message": {"content": json.dumps(model_output)}}]}
        turn = prepare_turn(self.corpus, "P-01 位于哪里？")
        client = ChatClient("http://127.0.0.1:8000/v1", "demo")
        with patch("qa.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as call:
            result = client.answer(turn)
            request = call.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8000/v1/chat/completions")
        self.assertEqual(json.loads(request.data)["messages"], turn["messages"])
        self.assertEqual(result["citations"], ["KG-01"])
        self.assertEqual(result["unknown_citations"], ["KG-99"])

    def test_model_client_retains_malformed_json_for_evaluation(self):
        client = ChatClient("http://127.0.0.1:8000/v1", "demo", max_tokens=160, json_mode=True)
        turn = prepare_turn(self.corpus, "P-01 位于哪里？")
        for malformed, reason in (("{", "invalid_json"), ('{"answer": 7}', "invalid_fields")):
            with self.subTest(reason=reason):
                response = {"choices": [{"message": {"content": malformed}}]}
                with patch("qa.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as call:
                    with self.assertRaisesRegex(ModelResponseError, reason) as caught:
                        client.answer(turn)
                request = json.loads(call.call_args.args[0].data)
                self.assertEqual(request["max_tokens"], 160)
                self.assertEqual(request["response_format"], {"type": "json_object"})
                self.assertEqual(caught.exception.content, malformed)

if __name__ == "__main__":
    unittest.main()
