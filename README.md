# 管廊运维知识问答 · Utility Tunnel KG-RAG

一个面向虚构管廊运维台账的问答 Demo。系统把规程文档和设备关系送给模型，并在页面上展示可追溯的证据。设备、区域、表单和文档均为虚构样例。

- **多轮设备指代和切换**。追问时继承明确的设备编号，当前提问指定新设备时更新检索目标。设备不明确时，由应用先询问编号。
- **按需图谱查询**。常规问答检索最多两跳，查设备表单归档时沿「设备 → 区域 → 表单 → 档案夹」查询。
- **可复跑的三组对照**。同一批问题分别使用无检索、仅文档和文档＋图谱证据。

## 快速启动

使用 Python 3.11 或更新版本。在仓库根目录用一条命令启动本机证据预览，默认模式只依赖 Python 标准库。

```text
python demo.py --suite benchmark
```

打开 [本地问答页](http://127.0.0.1:9010)。端口被占用时可加 `--port 9011`。尝试下面任意一段，再用「新会话」重新开始。

| 前一轮 | 追问 | 预期证据 |
| --- | --- | --- |
| P-04 用哪张表？ | 现在只看 P-08，别再查 P-04。要填哪张表？ | P-08 → D 区 → R-05 |
| P-05 用哪张表？ | 那它的表单归档到哪里？ | P-05 → C 区 → R-04 → 演示档案夹 C |
| P-08 在哪个区？ | 归哪个小组负责？ | P-08 → 丁组 |

### 演示截图

| 显式切换设备 | 按需查询归档 |
| --- | --- |
| ![切换到 P-08 后召回 R-05 的图谱证据](docs/device-switch.png) | ![追问 P-05 表单归档，召回 R-04 到档案夹 C 的证据](docs/archive-followup.png) |

## 架构

```text
问题 + 最近用户提问
   ├─ 文档关键词检索  →  DOC 证据
   └─ 实体与指代解析  →  图谱关系查询  →  KG 证据
                              ↓
                    证据预览 / 模型回答与引用
```

| 文件 | 职责 |
| --- | --- |
| [qa.py](qa.py) | 解析设备、检索、组装证据和模型请求 |
| [demo.py](demo.py) | 提供本机页面和问答接口 |
| [neo4j_adapter.py](neo4j_adapter.py) | 可选的 Neo4j 参数化查询 |
| [evaluate.py](evaluate.py) | 固定问题、历史和系统提示，切换三组证据输入 |
| [compare_preview.py](compare_preview.py) | 校验评测协议并比较两种图谱后端的逐题证据 |
| [data/](data/) | 12 道快速验收题、50 道回归题及对应的虚构语料 |

## 复跑评测

```text
python -m unittest discover -s tests -v
python evaluate.py --suite benchmark
```

在 50 道合成回归题中，有 38 道标注了完整证据。仅文档组完整召回 **12/38**，文档＋图谱组完整召回 **37/38**。这组数据衡量本地样例的证据召回。真实 Neo4j 联调已在同一题集上通过逐题对照。真实模型基线中，50 题的文档＋图谱组在 38 道可作答题上答对 23 道，其中 18 道的引用也通过复核。接入应用层澄清后，同一题集每组应澄清题的通过数由 **0/6 提升到 6/6**。 [生成评测与案例](docs/generation-evaluation.md) · [证据格式 A/B 对照](docs/evidence-layout.md) [评测口径与失败案例](docs/experiments.md)

## 接入 Neo4j

创建本地输出目录并生成测试数据导入脚本。两套样例使用各自的 `dataset` 字段，导入用 `MERGE` 重跑同一份脚本可复用节点和关系。

```text
python -c "from pathlib import Path; Path('artifacts').mkdir(exist_ok=True)"
python export_neo4j.py artifacts/neo4j_demo.cypher
python export_neo4j.py --suite benchmark artifacts/neo4j_benchmark.cypher
```

将对应脚本导入 Neo4j 测试库。在项目 Python 环境中安装 `py2neo==2021.2.4`，设置 `NEO4J_URI`、`NEO4J_USER` 和 `NEO4J_PASSWORD` 后运行。

```text
python evaluate.py --suite benchmark --out artifacts/benchmark_fixture.json
python evaluate.py --suite benchmark --neo4j --out artifacts/benchmark_neo4j.json
python compare_preview.py artifacts/benchmark_fixture.json artifacts/benchmark_neo4j.json
python demo.py --suite benchmark --neo4j
```

## 接入模型服务

模型适配器使用 OpenAI 兼容的 `/v1/chat/completions`。下面以本机转发地址为例，模型名按实际部署修改。服务需要认证时，通过进程环境设置 `LLM_API_KEY`。

```powershell
$env:LLM_BASE_URL = "http://127.0.0.1:8000/v1"
$env:LLM_MODEL = "your-model-name"
python demo.py --suite benchmark --infer
```

在已配置相同模型地址的终端中，可通过 `python evaluate.py --infer --out artifacts/model_smoke.json` 跑 12 题生成验收。回答使用包含 `answer`、`status` 和 `citations` 的 JSON，评测文件记录漏召回证据与无效引用。模型接口支持 JSON 对象模式时，可设置 `LLM_JSON_MODE=1`。用 `LLM_MAX_TOKENS` 配置生成长度上限，默认 256。

## Neo4j 与模型联合演示

完成前两节的数据库导入和模型配置后，同时启用两个后端。此次联合验收使用 Neo4j Community 2026.02.2、Ollama 上的 Qwen2.5-3B 和虚构台账。模型使用 JSON 对象模式，生成上限为 160 tokens。

```powershell
$env:LLM_JSON_MODE = "1"
$env:LLM_MAX_TOKENS = "160"
python demo.py --suite benchmark --neo4j --infer
```

页面选「文档＋图谱」和「关系链」。每轮可以查看实际使用的关系链证据编号和图谱来源。

| 操作 | 联合验收结果 |
| --- | --- |
| 问「P-05 用哪张表？」 | 回答 R-04，引用 `KG-12` 和 `KG-16`。 |
| 同一会话追问「那它的表单归档到哪里？」 | 回答演示档案夹 C，引用 `KG-12`、`KG-16` 和 `KG-23`。 |
| 点击「新会话」，问「巡检设备在哪个区？」 | 系统要求提供设备编号，由应用层直接返回。 |
