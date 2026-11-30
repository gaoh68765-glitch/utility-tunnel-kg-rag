import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter
from urllib.error import URLError

from neo4j_adapter import GraphLookupError, Neo4jLookup
from qa import (
    ChatClient, EVIDENCE_LAYOUTS, MODES, ROOT, SUITE_FILES, ModelResponseError,
    answer_turn, load_corpus, prepare_turn,
)


def main():
    parser = argparse.ArgumentParser(description="运行固定样例的三组证据对照")
    parser.add_argument("--suite", choices=SUITE_FILES, default="smoke", help="选择 12 题或 50 题")
    parser.add_argument("--infer", action="store_true", help="调用配置的模型地址")
    parser.add_argument("--neo4j", action="store_true", help="从 Neo4j 查询图谱证据")
    parser.add_argument("--mode", choices=MODES, help="只跑指定证据组，默认跑全部三组")
    parser.add_argument("--evidence-layout", choices=EVIDENCE_LAYOUTS, default="list")
    parser.add_argument("--cases", type=Path, help="自定义题集，语料仍由 --suite 选择")
    parser.add_argument("--out", type=Path, help="保存逐题结果的 JSON 路径")
    args = parser.parse_args()
    if args.infer and args.out is None:
        parser.error("模型评测需用 --out 保存逐题结果")
    if args.out is not None and args.out.exists():
        parser.error("输出文件已存在，请指定新路径")

    try:
        client = ChatClient.from_env() if args.infer else None
        graph_lookup = Neo4jLookup.from_env(args.suite) if args.neo4j else None
    except (ValueError, GraphLookupError) as error:
        parser.error(str(error))
    corpus = load_corpus(args.suite)
    case_file = args.cases or ROOT / "data" / SUITE_FILES[args.suite]
    try:
        case_bytes = case_file.read_bytes()
        cases = json.loads(case_bytes)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not isinstance(cases, list) or not cases:
        parser.error("评测题集必须是非空 JSON 列表")
    modes = (args.mode,) if args.mode else MODES
    details = []
    for index, case in enumerate(cases, start=1):
        if client:
            print(f"{index}/{len(cases)} {case['id']}", file=sys.stderr, flush=True)
        question, history = case["turns"][-1], case["turns"][:-1]
        for mode in modes:
            start = perf_counter()
            try:
                turn = prepare_turn(corpus, question, history, mode, graph_lookup, args.evidence_layout)
                result = answer_turn(turn, client)
            except ModelResponseError as error:
                result = {"status": "error", "answer": "", "citations": [], "unknown_citations": [],
                          "reply_source": "model", "model_error": str(error), "raw_model_output": error.content}
            except GraphLookupError as error:
                parser.exit(1, f'{case["id"]} / {mode} {error}\n')
            except (URLError, TimeoutError, ValueError, TypeError, KeyError, IndexError) as error:
                parser.exit(1, f'{case["id"]} / {mode} 模型调用失败（{type(error).__name__}）\n')
            elapsed_ms = round((perf_counter() - start) * 1000, 2)
            evidence_ids = [item["id"] for item in turn["evidence"]]
            expected = case["evidence_ids"]
            distractors = case.get("distractor_ids", [])
            details.append({
                "case_id": case["id"], "category": case["category"], "mode": mode,
                "turns": case["turns"], "expected_status": case["status"],
                "challenge": case.get("challenge"),
                "resolved_entities": turn["entities"],
                "max_graph_hops": turn["max_graph_hops"],
                "path_evidence_ids": turn["path_evidence_ids"],
                "expected_facts": case["facts"], "expected_evidence_ids": expected,
                "retrieved_evidence_ids": evidence_ids, "retrieved_evidence": turn["evidence"],
                "missing_evidence_ids": sorted(set(expected) - set(evidence_ids)),
                "retrieved_distractor_ids": sorted(set(distractors) & set(evidence_ids)),
                "elapsed_ms": elapsed_ms,
                **result,
            })

    summary = {
        "suite": args.suite,
        "case_file": case_file.name,
        "evidence_layout": args.evidence_layout,
        "cases_sha256": hashlib.sha256(case_bytes).hexdigest(),
        "corpus_sha256": hashlib.sha256(
            json.dumps(corpus, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest(),
        "categories": dict(Counter(case["category"] for case in cases)),
        "backend": "model" if client else "preview",
        "model": client.model if client else None,
        "graph_backend": "neo4j" if graph_lookup else "fixture",
        "questions": len(cases),
        "runs": len(details),
        "retrieval_checks": {},
    }
    for mode in modes:
        rows = [row for row in details if row["mode"] == mode]
        labelled = [row for row in rows if row["expected_evidence_ids"]]
        summary["retrieval_checks"][mode] = {
            "all_expected_sources_retrieved": sum(
                set(row["expected_evidence_ids"]) <= set(row["retrieved_evidence_ids"])
                for row in labelled
            ),
            "questions_with_labelled_sources": len(labelled),
            "questions_with_labelled_distractors_retrieved": sum(
                bool(row["retrieved_distractor_ids"]) for row in rows
            ),
        }
    if client:
        summary["model_settings"] = client.settings
        summary["model_calls"] = sum(row["reply_source"] == "model" for row in details)
        summary["generation_checks"] = {
            mode: {
                "valid_response": sum(row["status"] != "error" for row in details if row["mode"] == mode),
                "rule_clarifications": sum(
                    row["reply_source"] == "clarification" for row in details if row["mode"] == mode
                ),
                "expected_status_match": sum(
                    row["status"] == row["expected_status"] for row in details if row["mode"] == mode
                ),
                "unknown_citation_rows": sum(bool(row["unknown_citations"]) for row in details if row["mode"] == mode),
            }
            for mode in modes
        }
    if args.out is not None:
        with args.out.open("x", encoding="utf-8") as destination:
            json.dump({"summary": summary, "results": details}, destination, ensure_ascii=False, indent=2)
            destination.write("\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
