import os


GRAPH_DATASETS = {"smoke": "utility_tunnel_demo", "benchmark": "utility_tunnel_benchmark"}

GRAPH_QUERY = """
MATCH path = (source:TunnelDemoEntity {dataset: $dataset})
    -[:TUNNEL_DEMO_FACT*1..2]->(target:TunnelDemoEntity {dataset: $dataset})
WHERE source.name IN $entities
    AND all(rel IN relationships(path) WHERE rel.dataset = $dataset)
UNWIND relationships(path) AS fact
WITH fact, min(length(path)) AS depth
RETURN fact.id AS id, startNode(fact).name AS subject,
       fact.kind AS relation, endNode(fact).name AS object
ORDER BY depth, id
"""
GRAPH_QUERIES = {
    hops: GRAPH_QUERY.replace("*1..2", f"*1..{hops}") for hops in (1, 2, 3)
}


class GraphLookupError(RuntimeError):
    pass


class Neo4jLookup:
    def __init__(self, graph, driver_errors=(), suite="smoke"):
        self.graph = graph
        self.driver_errors = driver_errors
        self.dataset = GRAPH_DATASETS[suite]

    @classmethod
    def from_env(cls, suite="smoke"):
        uri = os.getenv("NEO4J_URI")
        user = os.getenv("NEO4J_USER")
        password = os.getenv("NEO4J_PASSWORD")
        if not (uri and user and password):
            raise ValueError("需要配置 NEO4J_URI、NEO4J_USER 和 NEO4J_PASSWORD")
        try:
            from py2neo import Graph
            from py2neo.errors import ConnectionBroken, ConnectionUnavailable, Neo4jError
        except ImportError as error:
            raise ValueError("启用 Neo4j 前请安装 py2neo") from error
        driver_errors = (ConnectionBroken, ConnectionUnavailable, Neo4jError, OSError)
        try:
            graph = Graph(uri, auth=(user, password))
        except driver_errors as error:
            raise GraphLookupError("无法连接 Neo4j，请检查地址和认证") from error
        return cls(graph, driver_errors, suite)

    def __call__(self, entities, max_hops=2):
        if not entities:
            return []
        try:
            return self.graph.run(
                GRAPH_QUERIES[max_hops], {"dataset": self.dataset, "entities": entities}
            ).data()
        except self.driver_errors as error:
            raise GraphLookupError("Neo4j 查询失败，请检查导入状态和连接") from error
