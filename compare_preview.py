import argparse
import json
from pathlib import Path


PROTOCOL_FIELDS = ("suite", "cases_sha256", "corpus_sha256")
RESULT_FIELDS = ("status", "resolved_entities", "max_graph_hops", "retrieved_evidence")


def preview_rows(report, graph_backend):
    summary = report["summary"]
    if summary["backend"] != "preview" or summary["graph_backend"] != graph_backend:
        raise ValueError(f"需要 {graph_backend} 后端的证据预览报告")
    rows = report["results"]
    indexed = {(row["case_id"], row["mode"]): row for row in rows}
    if not rows or len(indexed) != len(rows) or len(rows) != summary["runs"]:
        raise ValueError("报告包含重复、缺失或无效的评测行")
    return indexed


def compare_reports(fixture, neo4j):
    left = preview_rows(fixture, "fixture")
    right = preview_rows(neo4j, "neo4j")
    for field in PROTOCOL_FIELDS:
        if fixture["summary"][field] != neo4j["summary"][field]:
            raise ValueError(f"两份报告的 {field} 不一致")
    if left.keys() != right.keys():
        raise ValueError("两份报告的题目与证据组不一致")

    differences = []
    for case_id, mode in sorted(left):
        key = case_id, mode
        fields = [field for field in RESULT_FIELDS if left[key][field] != right[key][field]]
        if fields:
            differences.append({"case_id": case_id, "mode": mode, "fields": fields})
    return {
        "suite": fixture["summary"]["suite"],
        "runs": len(left),
        "matching_rows": len(left) - len(differences),
        "differences": differences,
    }


def main():
    parser = argparse.ArgumentParser(description="逐题对比内存样例和 Neo4j 的证据预览")
    parser.add_argument("fixture", type=Path)
    parser.add_argument("neo4j", type=Path)
    args = parser.parse_args()
    try:
        fixture = json.loads(args.fixture.read_bytes())
        neo4j = json.loads(args.neo4j.read_bytes())
        result = compare_reports(fixture, neo4j)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result["differences"]))


if __name__ == "__main__":
    raise SystemExit(main())
