import argparse
import json
from pathlib import Path

from neo4j_adapter import GRAPH_DATASETS
from qa import SUITE_FILES, load_corpus


def cypher_for(facts, suite="smoke"):
    dataset = GRAPH_DATASETS[suite]
    for fact in facts:
        subject = json.dumps(fact["subject"], ensure_ascii=False)
        target = json.dumps(fact["object"], ensure_ascii=False)
        fact_id = json.dumps(fact["id"])
        relation = json.dumps(fact["relation"], ensure_ascii=False)
        scope = f'dataset: "{dataset}"'
        yield (
            f"MERGE (source:TunnelDemoEntity {{{scope}, name: {subject}}})\n"
            f"MERGE (target:TunnelDemoEntity {{{scope}, name: {target}}})\n"
            f"MERGE (source)-[fact:TUNNEL_DEMO_FACT {{{scope}, id: {fact_id}}}]->(target)\n"
            f"SET fact.kind = {relation};"
        )


def main():
    parser = argparse.ArgumentParser(description="将虚构图谱导出为 Neo4j Cypher")
    parser.add_argument("out", type=Path)
    parser.add_argument("--suite", choices=SUITE_FILES, default="smoke")
    args = parser.parse_args()
    statements = cypher_for(load_corpus(args.suite)["facts"], args.suite)
    with args.out.open("x", encoding="utf-8") as destination:
        destination.write("\n\n".join(statements) + "\n")


if __name__ == "__main__":
    main()
