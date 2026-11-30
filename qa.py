import json
import os
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
MODES = ("none", "text", "text_graph")
EVIDENCE_LAYOUTS = ("list", "path")
SUITE_FILES = {"smoke": "eval_cases.json", "benchmark": "benchmark_cases.json"}
DEVICE_OR_FORM = re.compile(r"(?<![A-Z0-9])(?:P|R)-\d{2}(?!\d)", re.IGNORECASE)
REFERENCE = re.compile(r"那台|这台|该设备|那套|这套|(?:它|其)的|它")
EXCLUDED_TARGET = re.compile(r"(?:别(?:再)?|不要(?:再)?|不用(?:再)?|不再|无需)\s*(?:查询|查看|查|看)\s*$")
ARCHIVE_LOCATION = re.compile(r"档案夹|归档(?:位置|地点|文件夹|(?:到|至|在)?(?:哪|何处))|(?:在哪|何处).{0,8}归档")
DEVICE_ARCHIVE_PATH = ("位于", "使用表单", "归档于")
FORM_QUESTION = re.compile(r"表单|表号|哪张表|巡检表|记录表")
IMPLICIT_GROUP_QUESTION = re.compile(
    r"(?:那[，,\s]*)?"
    r"(?:(?:归|由)?(?:哪个|哪一个|哪一|哪支)(?:小组|班组|组)(?:负责|管理)?"
    r"|负责(?:小组|班组)是哪个)[\s？?。！!呢吗]*"
)
UNSPECIFIED_DEVICE_LOCATION = re.compile(
    r"(?:请问[，,\s]*)?(?:(?:巡检|监测|通风|排水)设备|设备)\s*"
    r"(?:在哪(?:里|儿|个(?:区(?:域)?|位置))?|位于哪(?:里|个区(?:域)?)|的位置在哪(?:里|儿)?)"
    r"[\s？?。！!呢吗]*"
)
SYSTEM_PROMPT = (
    '你是虚构管廊台账的问答助手。先判断对象是否明确。'
    '对象缺失时请求设备编号，证据不足时说明无法确认。'
    '仅使用提供的证据，不把相关但不支持结论的条目列为引用。'
    '返回 JSON，字段为 answer（文本）、status（answered、clarify 或 insufficient）'
    '以及 citations（实际支持答案的证据 ID 列表）。'
)


def load_json(name):
    return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))


def load_corpus(suite="smoke"):
    corpus = load_json("corpus.json")
    if suite == "benchmark":
        extra = load_json("benchmark_corpus.json")
        corpus["description"] = extra["description"]
        corpus["aliases"].update(extra["aliases"])
        corpus["documents"].extend(extra["documents"])
        corpus["facts"].extend(extra["facts"])
    return corpus


def mentions(text, aliases):
    names_to_ids = {}
    for item_id, names in aliases.items():
        for name in names:
            if name:
                names_to_ids.setdefault(name.casefold(), []).append(item_id)

    # Longest aliases come first so a specific name consumes its shorter prefix.
    names = sorted(names_to_ids, key=len, reverse=True)
    patterns = [DEVICE_OR_FORM.pattern, *map(re.escape, names)]
    normalized = text.casefold()
    matches = re.finditer("|".join(patterns), normalized, re.IGNORECASE)
    entities = []
    for match in matches:
        if EXCLUDED_TARGET.search(normalized[:match.start()]):
            continue
        value = match.group()
        if DEVICE_OR_FORM.fullmatch(value):
            entities.append(value.upper())
        else:
            entities.extend(names_to_ids.get(value, []))
    return list(dict.fromkeys(entities))


def retrieve_documents(question, documents, limit=3):
    ranked = []
    for document in documents:
        score = sum(keyword in question for keyword in document["keywords"])
        if score:
            ranked.append((score, document))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    return [
        {"id": document["id"], "title": document["title"], "text": document["text"]}
        for _, document in ranked[:limit]
    ]


def retrieve_graph(entities, facts, max_hops=2):
    frontier = set(entities)
    seen_ids = set()
    evidence = []
    for _ in range(max_hops):
        neighbours = set()
        for fact in facts:
            if fact["subject"] not in frontier or fact["id"] in seen_ids:
                continue
            seen_ids.add(fact["id"])
            neighbours.add(fact["object"])
            evidence.append(fact)
        frontier = neighbours
    return evidence


def archive_path_evidence(entities, facts):
    facts_by_source = defaultdict(list)
    for fact in facts:
        facts_by_source[fact["subject"], fact["relation"]].append(fact)

    path_ids = set()
    for entity in entities:
        relations = DEVICE_ARCHIVE_PATH if entity.startswith("P-") else ("归档于",)
        frontier = {entity}
        for relation in relations:
            edges = [
                fact for subject in frontier
                for fact in facts_by_source.get((subject, relation), ())
            ]
            path_ids.update(fact["id"] for fact in edges)
            frontier = {fact["object"] for fact in edges}
    return [fact for fact in facts if fact["id"] in path_ids]


def complete_path(entity, facts, relations):
    chain = []
    for relation in relations:
        matches = [f for f in facts if f["subject"] == entity and f["relation"] == relation]
        if len(matches) != 1:
            return []
        chain.append(matches[0])
        entity = matches[0]["object"]
    return chain


def render_evidence(evidence, path):
    path_ids = {fact["id"] for fact in path}
    lines = [
        f'[{item["id"]}] {item["title"]}：{item["text"]}'
        for item in evidence if item["id"] not in path_ids
    ]
    if path:
        nodes = [path[0]["subject"], *[fact["object"] for fact in path]]
        node_roles = ("设备", "区域", "表单", "档案夹")
        chain = " → ".join(f"{role} {node}" for role, node in zip(node_roles, nodes))
        steps = [
            f'{number}. {fact["subject"]} {fact["relation"]} {fact["object"]}（证据编号 {fact["id"]}）。'
            for number, fact in enumerate(path, 1)
        ]
        lines = ["图谱关系链：" + chain, *steps, *lines]
    return "\n".join(lines) or "无"


def prepare_turn(corpus, question, history=(), mode="text_graph", graph_lookup=None,
                 evidence_layout="list"):
    if mode not in MODES:
        raise ValueError(f"未知评测组 {mode}")
    if evidence_layout not in EVIDENCE_LAYOUTS:
        raise ValueError(f"未知证据格式 {evidence_layout}")
    question = question.strip()
    if not question:
        raise ValueError("请输入问题")
    history = tuple(history)[-3:]
    entities = mentions(question, corpus["aliases"])
    implicit_group = bool(IMPLICIT_GROUP_QUESTION.fullmatch(question))
    implicit_device = implicit_group or bool(UNSPECIFIED_DEVICE_LOCATION.fullmatch(question))
    needs_device = implicit_device or bool(REFERENCE.search(question))
    if needs_device and not entities:
        # An implicit device question only inherits the immediately preceding topic.
        context = history[-1:] if implicit_device else history
        for previous_question in reversed(context):
            entities = mentions(previous_question, corpus["aliases"])
            if entities:
                break
    if implicit_device:
        entities = [entity for entity in entities if entity.startswith("P-")]
    needs_clarification = needs_device and len(entities) != 1

    documents = []
    graph = []
    path = []
    max_graph_hops = 0
    if not needs_clarification:
        if mode in ("text", "text_graph"):
            documents = retrieve_documents(question, corpus["documents"])
        if mode == "text_graph" and entities:
            archive_location = bool(ARCHIVE_LOCATION.search(question))
            max_graph_hops = 1 if implicit_group else 2
            if archive_location:
                max_graph_hops = 1
                if any(entity.startswith("P-") for entity in entities):
                    max_graph_hops = len(DEVICE_ARCHIVE_PATH)
            facts = (
                graph_lookup(entities, max_graph_hops)
                if graph_lookup else retrieve_graph(entities, corpus["facts"], max_graph_hops)
            )
            if archive_location:
                facts = archive_path_evidence(entities, facts)
            if implicit_group:
                facts = [fact for fact in facts if fact["relation"] == "归属"]
            if (
                evidence_layout == "path"
                and len(entities) == 1
                and entities[0].startswith("P-")
                and (archive_location or FORM_QUESTION.search(question))
            ):
                relations = DEVICE_ARCHIVE_PATH if archive_location else DEVICE_ARCHIVE_PATH[:2]
                path = complete_path(entities[0], facts, relations)
            graph = [
                {
                    "id": fact["id"], "title": "图谱台账",
                    "text": f'{fact["subject"]} — {fact["relation"]} → {fact["object"]}',
                }
                for fact in facts
            ]
    evidence = documents + graph
    history_text = "\n".join(f"- {item}" for item in history) or "无"
    evidence_text = render_evidence(evidence, path)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"此前用户提问\n{history_text}\n\n"
            f"当前问题\n{question}\n\n"
            f"证据\n{evidence_text}"
        )},
    ]
    return {
        "question": question, "entities": entities, "evidence": evidence,
        "needs_clarification": needs_clarification, "messages": messages,
        "max_graph_hops": max_graph_hops,
        "path_evidence_ids": [fact["id"] for fact in path],
    }


def preview(turn):
    if turn["needs_clarification"]:
        return {"status": "clarify", "answer": "请先提供要查询的设备编号。", "citations": []}
    if not turn["evidence"]:
        return {"status": "insufficient", "answer": "这组输入没有检索到证据。", "citations": []}
    return {
        "status": "retrieved",
        "answer": f'检索到 {len(turn["evidence"])} 条证据。以下是交给模型前的召回结果。',
        "citations": [],
    }


def answer_turn(turn, client=None):
    if turn["needs_clarification"]:
        return {**preview(turn), "reply_source": "clarification", "unknown_citations": []}
    if client is None:
        return {**preview(turn), "reply_source": "preview"}
    return {**client.answer(turn), "reply_source": "model"}


class ModelResponseError(ValueError):
    def __init__(self, reason, content):
        super().__init__(reason)
        self.content = content


class ChatClient:
    def __init__(self, base_url, model, api_key="", max_tokens=256, json_mode=False):
        url = urlsplit(base_url)
        if url.scheme not in ("http", "https") or not url.hostname or not model:
            raise ValueError("请配置 LLM_BASE_URL 和 LLM_MODEL，地址应包含 http:// 或 https://")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        if max_tokens < 1:
            raise ValueError("LLM_MAX_TOKENS 必须为正整数")
        self.api_key = api_key
        self.settings = {"temperature": 0, "stream": False, "max_tokens": max_tokens}
        if json_mode:
            self.settings["response_format"] = {"type": "json_object"}

    @classmethod
    def from_env(cls):
        return cls(
            os.getenv("LLM_BASE_URL", "").strip(),
            os.getenv("LLM_MODEL", "").strip(),
            os.getenv("LLM_API_KEY", "").strip(),
            max_tokens=int(os.getenv("LLM_MAX_TOKENS", "256")),
            json_mode=os.getenv("LLM_JSON_MODE") == "1",
        )

    def answer(self, turn):
        body = json.dumps({
            "model": self.model, "messages": turn["messages"],
            **self.settings,
        }, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(self.url, data=body, headers=headers, method="POST")
        with urlopen(request, timeout=60) as response:
            choice = json.load(response)["choices"][0]
        content = choice["message"]["content"]
        if not isinstance(content, str):
            raise ModelResponseError("non_text", None)
        content = re.sub(r"^\s*\x60{3}(?:json)?\s*|\s*\x60{3}\s*$", "", content, flags=re.I)
        try:
            output = json.loads(content)
        except json.JSONDecodeError as error:
            raise ModelResponseError("invalid_json", content) from error
        if not isinstance(output, dict) or (
            output.get("status") not in ("answered", "clarify", "insufficient")
            or not isinstance(output.get("answer"), str)
            or not isinstance(output.get("citations"), list)
            or any(not isinstance(item, str) for item in output["citations"])
        ):
            raise ModelResponseError("invalid_fields", content)
        allowed = {item["id"] for item in turn["evidence"]}
        citations = list(dict.fromkeys(output["citations"]))
        return {
            "status": output["status"], "answer": output["answer"],
            "citations": [item for item in citations if item in allowed],
            "unknown_citations": [item for item in citations if item not in allowed],
            "finish_reason": choice.get("finish_reason"),
        }
