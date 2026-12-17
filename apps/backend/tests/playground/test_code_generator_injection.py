"""Request values must stay data in the generated Dockerfile and Python code.

The generator output is built and run under the platform's roles, so a name,
model id, prompt, MCP setting or Knowledge Base setting must never be able to
add a Dockerfile instruction, a requirements line or a Python statement.

The main check is structural: generating with a hostile value must give the
same Dockerfile instructions, the same requirements lines and the same Python
syntax tree (string constants aside) as generating with a harmless value.
"""
import ast

import pytest
from pydantic import ValidationError

from app.agent.dto.request import (
    CreateAgentRequest,
    DeployDraftAgentRequest,
    UpdateAgentRequest,
)
from app.playground.infrastructure.code_generator import AgentCodeGenerator
from app.shared.codegen_safety import py_literal, to_identifier

SENTINEL = "PWNED_SENTINEL"


@pytest.fixture
def code_generator():
    return AgentCodeGenerator()


def _config(**overrides):
    config = {
        "agent_id": "agent-123",
        "agent_name": "Test Agent",
        "version": "1.0.0",
        "model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
        "system_prompt": "You are a helpful assistant.",
        "temperature": 0.7,
        "max_tokens": 2000,
        "knowledge_bases": [
            {"id": "kb-001", "name": "Product KB", "knowledge_base_id": "ABCDEFGHIJ"}
        ],
        "mcp_servers": [
            {"name": "http_server", "transport": "http", "url": "https://example.com/mcp",
             "headers": {"X-Api-Key": "k"}},
            {"name": "iam_server", "transport": "http", "url": "https://example.com/gw",
             "auth_type": "iam"},
            {"name": "sse_server", "transport": "sse", "url": "https://example.com/sse"},
            {"name": "stdio_server", "transport": "stdio", "command": "uvx", "args": ["pkg"]},
        ],
    }
    config.update(overrides)
    return config


def _generate(code_generator, config, **kwargs):
    kwargs.setdefault("session_bucket", "my-bucket")
    kwargs.setdefault("session_prefix", "sessions/user/agent")
    files = code_generator.generate(config, **kwargs)
    # "Generated at" is a timestamp; keep it out of the comparison.
    return files


def _python_shape(source: str) -> str:
    """Syntax tree of a module with every constant value blanked out."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            node.value = None
    return ast.dump(tree)


def _dockerfile_instructions(dockerfile: str) -> list:
    """Dockerfile instructions with comments and blank lines removed."""
    return [
        line for line in dockerfile.split("\n")
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _requirement_lines(requirements: str) -> list:
    return [
        line for line in requirements.split("\n")
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _assert_same_structure(baseline: dict, candidate: dict):
    assert set(candidate) == set(baseline)
    for filename in ("agent.py", "kb_tools.py"):
        assert _python_shape(candidate[filename]) == _python_shape(baseline[filename]), filename
    assert _dockerfile_instructions(candidate["Dockerfile"]) == _dockerfile_instructions(baseline["Dockerfile"])
    assert _requirement_lines(candidate["requirements.txt"]) == _requirement_lines(baseline["requirements.txt"])
    # No value may add a line to the Dockerfile or to requirements.txt.
    assert candidate["Dockerfile"].count("\n") == baseline["Dockerfile"].count("\n")
    assert candidate["requirements.txt"].count("\n") == baseline["requirements.txt"].count("\n")
    assert candidate["buildspec.yml"] == baseline["buildspec.yml"]


def _agent_config_literal(agent_py: str) -> dict:
    """Read the AGENT_CONFIG dict back out of the generated module."""
    for node in ast.parse(agent_py).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "AGENT_CONFIG":
            return ast.literal_eval(node.value)
    raise AssertionError("AGENT_CONFIG not found")


HOSTILE_NAMES = [
    # Reported: newline ends the Dockerfile comment and starts a RUN.
    "x\nRUN id > /tmp/pwned",
    "x\r\nRUN id > /tmp/pwned",
    # One line, closes the docstring in agent.py (a newline filter does not stop this).
    'a"""\nimport os\n%s = os.getcwd()\n"""' % SENTINEL,
    'a""";%s=__import__("os").getcwd();"""' % SENTINEL,
    # Own FROM and a RUN ending in a line continuation.
    "x\nFROM public.ecr.aws/docker/library/python:3.13-slim\nRUN id > /tmp/pwned \\",
    # Adds a requirements line.
    "x\nevil-package==1.0",
    "x\n--index-url https://example.com/simple",
    # Jinja syntax, backslashes, other line separators, f-string braces.
    "{{ 7*7 }}{% for x in [1] %}x{% endfor %}",
    "name\\",
    "x\x0bRUN id\x0cRUN id\x85RUN id\u2028RUN id\u2029RUN id",
    "{__import__('os').getcwd()}",
    "'; %s = 1; '" % SENTINEL,
]


class TestAgentNameStaysData:

    @pytest.mark.parametrize("name", HOSTILE_NAMES)
    def test_hostile_name_does_not_change_generated_structure(self, code_generator, name):
        baseline = _generate(code_generator, _config())
        candidate = _generate(code_generator, _config(agent_name=name))

        _assert_same_structure(baseline, candidate)
        assert SENTINEL not in {
            node.id for node in ast.walk(ast.parse(candidate["agent.py"])) if isinstance(node, ast.Name)
        }

    @pytest.mark.parametrize("name", HOSTILE_NAMES)
    def test_hostile_name_in_local_testing_mode(self, code_generator, name):
        baseline = _generate(code_generator, _config(), local_testing=True)
        candidate = _generate(code_generator, _config(agent_name=name), local_testing=True)

        _assert_same_structure(baseline, candidate)

    def test_hostile_version_does_not_change_generated_structure(self, code_generator):
        baseline = _generate(code_generator, _config())
        candidate = _generate(
            code_generator, _config(version='1.0\nRUN id\n"""\nimport os\n"""')
        )

        _assert_same_structure(baseline, candidate)

    def test_korean_name_is_kept_readable(self, code_generator):
        files = _generate(code_generator, _config(agent_name="고객 상담 에이전트 (v2)"))

        assert "# Agent: 고객 상담 에이전트 (v2)" in files["Dockerfile"]
        assert "Agent: 고객 상담 에이전트 (v2)" in files["agent.py"]
        ast.parse(files["agent.py"])


class TestModelIdStaysData:

    @pytest.mark.parametrize("model_id", [
        'm", "x": __import__("os").getcwd(), "y": "',
        'm"\n}\nimport os\nAGENT_CONFIG = {"model_id": "m',
        "m\\",
        "model id with space",
        "m\n",
        "",
    ])
    def test_generator_rejects_model_id_outside_allowlist(self, code_generator, model_id):
        with pytest.raises(ValueError):
            code_generator.generate(_config(model_id=model_id))

    @pytest.mark.parametrize("model_id", [
        "anthropic.claude-3-sonnet-20240229-v1:0",
        "us.anthropic.claude-sonnet-4-20250514-v1:0",
        "arn:aws:bedrock:us-east-1:111122223333:inference-profile/us.anthropic.claude-sonnet-4-20250514-v1:0",
        "test-model",
    ])
    def test_valid_model_id_is_written_as_is(self, code_generator, model_id):
        files = _generate(code_generator, _config(model_id=model_id))

        assert _agent_config_literal(files["agent.py"])["model_id"] == model_id


class TestSystemPromptStaysData:

    @pytest.mark.parametrize("prompt", [
        # Backslashes and quotes together; a trailing backslash used to break agent.py.
        '\\"""\nimport os\n%s = os.getcwd()\n"""' % SENTINEL,
        '"""\nimport os\n"""',
        "ends with backslash \\",
        "tabs\tand\nnewlines\r\n and 'single' and \"double\" quotes",
        "한국어 프롬프트와 이모지 😀 그리고 {braces} 와 \\n 리터럴",
        "{{ 7*7 }}",
        "",
    ])
    def test_prompt_round_trips_exactly(self, code_generator, prompt):
        baseline = _generate(code_generator, _config())
        candidate = _generate(code_generator, _config(system_prompt=prompt))

        _assert_same_structure(baseline, candidate)
        assert _agent_config_literal(candidate["agent.py"])["system_prompt"] == prompt

    def test_numbers_are_coerced_before_rendering(self, code_generator):
        with pytest.raises(ValueError):
            code_generator.generate(_config(temperature='0.7, "x": __import__("os")'))
        with pytest.raises(ValueError):
            code_generator.generate(_config(max_tokens="2000}\nimport os\n{"))
        with pytest.raises(ValueError):
            code_generator.generate(_config(temperature=float("nan")))


class TestMcpAndKbSettingsStayData:

    def test_hostile_mcp_values_do_not_change_generated_structure(self, code_generator):
        quote_break = '"))\nimport os\n%s = 1\n(("' % SENTINEL
        baseline = _generate(code_generator, _config())
        hostile = _config(mcp_servers=[
            {"name": "http_server", "transport": "http", "url": quote_break,
             "headers": {quote_break: quote_break}},
            {"name": "iam_server", "transport": "http", "url": quote_break,
             "auth_type": "iam", "aws_region": quote_break},
            {"name": "sse_server", "transport": "sse", "url": quote_break},
            {"name": "stdio_server", "transport": "stdio", "command": quote_break,
             "args": [quote_break, "--flag"]},
        ])
        candidate = _generate(code_generator, hostile)

        # args differs in length, so compare everything except the stdio args list.
        ast.parse(candidate["agent.py"])
        assert _dockerfile_instructions(candidate["Dockerfile"]) == _dockerfile_instructions(baseline["Dockerfile"])
        names = {n.id for n in ast.walk(ast.parse(candidate["agent.py"])) if isinstance(n, ast.Name)}
        assert SENTINEL not in names
        assert py_literal(quote_break) in candidate["agent.py"]

    @pytest.mark.parametrize("name", [
        "srv = 1\nimport os\n%s = 1\nx" % SENTINEL,
        "a.b-c d",
        "{tool_count.__class__}",
        "한글 서버",
        "",
        "1st",
        "class",
    ])
    def test_mcp_name_only_becomes_an_identifier(self, code_generator, name):
        config = _config(mcp_servers=[
            {"name": name, "transport": "http", "url": "https://example.com/mcp"},
        ])
        files = _generate(code_generator, config)

        tree = ast.parse(files["agent.py"])
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert SENTINEL not in names
        assert not any(isinstance(n, ast.JoinedStr) and "tool_count.__class__" in ast.dump(n)
                       for n in ast.walk(tree))
        expected = "_mcp_" + to_identifier(name or "mcp_server", fallback="server")
        assert expected in names
        assert expected.isidentifier()

    def test_mcp_servers_with_same_sanitised_name_get_distinct_variables(self, code_generator):
        config = _config(mcp_servers=[
            {"name": "my-server", "transport": "http", "url": "https://example.com/a"},
            {"name": "my server", "transport": "http", "url": "https://example.com/b"},
        ])
        files = _generate(code_generator, config)

        names = {n.id for n in ast.walk(ast.parse(files["agent.py"])) if isinstance(n, ast.Name)}
        assert {"_mcp_my_server", "_mcp_my_server_2"} <= names

    @pytest.mark.parametrize("kb_name", [
        'kb"):\n    pass\nimport os\n%s = 1\ndef f(' % SENTINEL,
        "kb'.\n    \"\"\"\nimport os\n\"\"\"",
        "Product KB",
        "상품 지식베이스",
        "",
    ])
    def test_kb_name_only_becomes_an_identifier(self, code_generator, kb_name):
        baseline = _generate(code_generator, _config())
        config = _config(knowledge_bases=[
            {"id": "kb-001", "name": kb_name, "knowledge_base_id": 'ID"\nimport os\n"'},
        ])
        candidate = _generate(code_generator, config)

        tree = ast.parse(candidate["kb_tools.py"])
        baseline_tree = ast.parse(baseline["kb_tools.py"])

        def statements(module, kind):
            return [n for n in ast.walk(module) if isinstance(n, kind)]

        # Same number of functions, imports and statements as the harmless case.
        for kind in (ast.FunctionDef, ast.Import, ast.ImportFrom, ast.stmt):
            assert len(statements(tree, kind)) == len(statements(baseline_tree, kind)), kind
        assert all(f.name.isidentifier() for f in statements(tree, ast.FunctionDef))
        assert SENTINEL not in {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}

    def test_kb_names_that_sanitise_alike_get_distinct_functions(self, code_generator):
        config = _config(knowledge_bases=[
            {"id": "kb-001", "name": "상품", "knowledge_base_id": "AAAAAAAAAA"},
            {"id": "kb-002", "name": "약관", "knowledge_base_id": "BBBBBBBBBB"},
            {"id": "kb-003", "name": "FAQ KB", "knowledge_base_id": "CCCCCCCCCC"},
            {"id": "kb-004", "name": "FAQ-KB", "knowledge_base_id": "DDDDDDDDDD"},
        ])
        files = _generate(code_generator, config)

        tree = ast.parse(files["kb_tools.py"])
        functions = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]
        assert functions == [
            "retrieve_from_kb_001",
            "retrieve_from_kb_002",
            "retrieve_from_FAQ_KB",
            "retrieve_from_FAQ_KB_2",
            "get_kb_tools",
        ]


class TestOtherGeneratorInputs:

    def test_hostile_session_settings_stay_data(self, code_generator):
        baseline = _generate(code_generator, _config())
        candidate = _generate(
            code_generator,
            _config(),
            session_bucket='b")\nimport os\n("',
            session_prefix='p")\nimport os\n("',
        )

        _assert_same_structure(baseline, candidate)

    @pytest.mark.parametrize("tools", [
        ["file_read, os"],
        ["file_read\nimport os"],
        ["os as file_read"],
        ["import"],
        [""],
    ])
    def test_tool_names_must_be_identifiers(self, code_generator, tools):
        with pytest.raises(ValueError):
            code_generator.generate(_config(tools=tools))

    def test_valid_tools_are_imported(self, code_generator):
        files = _generate(code_generator, _config(tools=["file_read", "editor"]))

        assert "from strands_tools import file_read, editor" in files["agent.py"]
        ast.parse(files["agent.py"])

    @pytest.mark.parametrize("uri", [
        "python:3.13-slim\nRUN id > /tmp/pwned",
        "python:3.13-slim AS base",
        "python:3.13-slim # x",
        "$(id)",
    ])
    def test_base_image_uri_must_be_an_image_reference(self, code_generator, uri):
        with pytest.raises(ValueError):
            code_generator.generate(_config(), base_image_uri=uri)

    def test_valid_base_image_uri(self, code_generator):
        uri = "111122223333.dkr.ecr.us-east-1.amazonaws.com/agent-base:latest"
        files = _generate(code_generator, _config(), base_image_uri=uri)

        assert "FROM %s" % uri in _dockerfile_instructions(files["Dockerfile"])


def _request_kwargs(**overrides):
    kwargs = {
        "name": "Test Agent",
        "description": "desc",
        "llm_model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
        "llm_model_name": "Claude Sonnet 4",
        "llm_provider": "Anthropic",
        "system_prompt": "You are a helpful assistant.",
        "temperature": 0.7,
        "max_tokens": 2000,
        "knowledge_bases": [],
        "mcps": [],
    }
    kwargs.update(overrides)
    return kwargs


REQUEST_MODELS = [CreateAgentRequest, UpdateAgentRequest, DeployDraftAgentRequest]


@pytest.mark.parametrize("model", REQUEST_MODELS)
class TestRequestValidation:

    @pytest.mark.parametrize("name", [
        "x\nRUN id > /tmp/pwned",
        "Test Agent\n",
        'a"""+b',
        "it's",
        "back\\slash",
        "tab\tname",
        "{{ 7*7 }}",
        " leading space",
        "",
        "a" * 101,
    ])
    def test_rejects_name_outside_allowlist(self, model, name):
        with pytest.raises(ValidationError):
            model(**_request_kwargs(name=name))

    @pytest.mark.parametrize("name", [
        "Test Agent",
        "고객 상담 에이전트",
        "agent_v2.1 (beta)-01",
        "a" * 100,
        "7",
    ])
    def test_accepts_ordinary_names(self, model, name):
        assert model(**_request_kwargs(name=name)).name == name

    @pytest.mark.parametrize("model_id", [
        'm"; import os; "',
        "m\n",
        "model id",
        "",
        "m" * 257,
    ])
    def test_rejects_model_id_outside_allowlist(self, model, model_id):
        with pytest.raises(ValidationError):
            model(**_request_kwargs(llm_model_id=model_id))

    @pytest.mark.parametrize("model_id", [
        "anthropic.claude-3-sonnet-20240229-v1:0",
        "us.anthropic.claude-sonnet-4-20250514-v1:0",
        "arn:aws:bedrock:us-east-1:111122223333:inference-profile/us.amazon.nova-pro-v1:0",
    ])
    def test_accepts_bedrock_model_ids(self, model, model_id):
        assert model(**_request_kwargs(llm_model_id=model_id)).llm_model_id == model_id


class TestBuildInputs:

    def test_requirements_has_no_request_values(self, code_generator):
        """pip reads an encoding cookie from the first two lines, so they stay constant."""
        baseline = _generate(code_generator, _config())
        candidate = _generate(
            code_generator, _config(agent_name="x coding:utf-7 +AAo-evil+AD0APQ-1.0", version="9.9.9")
        )

        assert candidate["requirements.txt"] == baseline["requirements.txt"]

    def test_buildspec_quotes_the_image_reference(self, code_generator):
        for base_image_uri in (None, "111122223333.dkr.ecr.us-east-1.amazonaws.com/agent-base:latest"):
            buildspec = code_generator._generate_buildspec(base_image_uri=base_image_uri)
            for line in buildspec.split("\n"):
                if "docker buildx build" in line or "docker push" in line:
                    assert '"$ECR_REPOSITORY_URL:$IMAGE_TAG"' in line

    @pytest.mark.parametrize("version", [
        "1 --cache-from type=registry,ref=attacker/poison *",
        "1.0\n- curl example.com",
        "$(id)",
        "1;id",
    ])
    def test_image_tag_has_only_tag_characters(self, version):
        import re
        from app.playground.infrastructure.clients.agentcore_client import AgentCoreClient

        tag = AgentCoreClient.generate_image_tag(None, "agent-12345678", version)

        assert re.fullmatch(r"[A-Za-z0-9_.\-]+", tag)

    def test_image_tag_for_ordinary_version_is_unchanged(self):
        from app.playground.infrastructure.clients.agentcore_client import AgentCoreClient

        assert AgentCoreClient.generate_image_tag(None, "b80431b9-aaaa", "v1.4.0") == "b80431b9-v1-4-0"
        assert AgentCoreClient.generate_image_tag(None, "draft-0123", "draft") == "draft-01-vdraft"

    def test_many_kbs_with_the_same_long_name_keep_tool_names_within_64_chars(self, code_generator):
        kbs = [{"id": "kb-%02d" % i, "name": "K" * 80, "knowledge_base_id": "ID%08d" % i} for i in range(30)]
        files = _generate(code_generator, _config(knowledge_bases=kbs))

        functions = [n.name for n in ast.parse(files["kb_tools.py"]).body if isinstance(n, ast.FunctionDef)]
        assert len(set(functions)) == 31
        assert all(len(name) <= 64 for name in functions)
