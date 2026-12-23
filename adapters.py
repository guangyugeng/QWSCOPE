"""Only deployment-owned profiles select endpoints and credentials."""

import base64, json, os, re, shlex, ssl
import hashlib
from urllib.parse import urlsplit
from pathlib import Path
import httpx
import tracing
from offline import endpoint, check_sources


def profiles(tenant):
    return json.loads(Path(os.getenv("CONFIG", "services.json")).read_text()).get(
        tenant, {}
    )


def request(cfg, path="", body=None):
    url = cfg["url"].rstrip("/") + path
    endpoint(url)
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("invalid service")
    headers = tracing.headers()
    if cfg.get("tokenEnv"):
        headers["Authorization"] = "Bearer " + os.environ[cfg["tokenEnv"]]
    with httpx.Client(
        verify=ssl.create_default_context(cafile=cfg.get("ca")),
        trust_env=False,
        timeout=90,
    ) as client:
        res = (
            client.get(url, headers=headers)
            if body is None
            else client.post(url, json=body, headers=headers)
        )
        res.raise_for_status()
        return res.json()


def generate(cfg, alias, prompt):
    model = cfg["models"][alias]
    result = request(
        cfg,
        "/chat/completions",
        dict(
            model=model,
            messages=[dict(role="user", content=prompt)],
            temperature=0,
            max_tokens=cfg.get("_cap", 2048),
        ),
    )
    usage = result.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    if "_usage" in cfg:
        cfg["_usage"].update(usage)
    choice = result["choices"][0]
    cfg["_finish_reason"] = choice.get("finish_reason")
    return choice["message"]["content"], usage.get("total_tokens")


def commands(lang, code, packages, source):
    def put(name, data):
        return (
            "printf %s "
            + base64.b64encode(data.encode()).decode()
            + " | base64 -d > "
            + name
        )

    if not re.fullmatch(
        r"https://[a-zA-Z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._/-]*)?", source
    ):
        raise ValueError("source")
    deps = packages.split()
    if len(deps) > 15:
        raise ValueError("deps")
    # Keep user files across turns, but never mix package sets. The marker
    # is written only after installation and lives inside this sandbox.
    key = hashlib.sha256(json.dumps([source, lang, deps]).encode()).hexdigest()
    cmds = [
        "set -eu", "umask 077", "mkdir -p /workspace/agentops/files",
        "cd /workspace/agentops/files",
        f"envdir=/workspace/agentops/env-{key}",
    ]
    if deps:
        cmds += ['mkdir -p "$envdir"', 'if [ ! -f "$envdir/.ready" ]; then', 'cd "$envdir"']

    def finish_install():
        cmds.extend(['touch "$envdir/.ready"', "cd /workspace/agentops/files", "fi"])

    if lang == "Python":
        if not all(re.fullmatch(r"[\w][\w.-]*==[0-9][\w.-]*", d) for d in deps):
            raise ValueError("pin packages")
        if deps:
            cmds += [
                "python -m pip --isolated install --disable-pip-version-check --only-binary=:all: --target=packages -i "
                + source
                + " "
                + shlex.join(deps)
            ]
            finish_install()
            cmds.append('export PYTHONPATH="$envdir/packages"')
        cmds += [put("main.py", code), "python main.py"]
    elif lang == "Node.js":
        if not all(
            re.fullmatch(r"(@[\w.-]+/)?[\w][\w.-]*@[0-9][\w.-]*", d) for d in deps
        ):
            raise ValueError("pin packages")
        if deps:
            cmds += [
                "npm install --ignore-scripts --no-audit --no-fund --registry="
                + source
                + " "
                + shlex.join(deps)
            ]
            finish_install()
            cmds.append('export NODE_PATH="$envdir/node_modules"')
        cmds += [put("main.js", code), "node main.js"]
    elif lang == "Java":
        xml = ""
        for d in deps:
            if not re.fullmatch(r"[\w.-]+:[\w.-]+:[0-9][\w.-]*", d):
                raise ValueError("pin packages")
            xml += "<dependency><groupId>{}</groupId><artifactId>{}</artifactId><version>{}</version></dependency>".format(
                *d.split(":")
            )
        if deps:
            cmds += [
                put(
                    "settings.xml",
                    f"<settings><mirrors><mirror><id>internal</id><mirrorOf>*</mirrorOf><url>{source}</url></mirror></mirrors></settings>",
                ),
                put(
                    "pom.xml",
                    "<project><modelVersion>4.0.0</modelVersion><groupId>local</groupId><artifactId>app</artifactId><version>1</version><dependencies>"
                    + xml
                    + "</dependencies></project>",
                ),
                "mvn -B -s settings.xml dependency:copy-dependencies",
            ]
            finish_install()
        cmds += [put("Main.java", code), 'java -cp "$envdir/target/dependency/*" Main.java']
    else:
        raise ValueError("language")
    return "\n".join(cmds)


def sandbox(cfg, policy, task, *, runtime, identity):

    endpoint("https://" + cfg["domain"])
    check_sources(cfg, policy)
    image = policy["OCI"]
    lang = task["lang"]
    source = policy[{"Python": "PyPI", "Node.js": "npm", "Java": "Maven"}[lang]]
    if (
        image not in cfg["OCI"]
        or source
        not in cfg[{"Python": "PyPI", "Node.js": "npm", "Java": "Maven"}[lang]]
    ):
        raise PermissionError()
    script = commands(lang, task["text"], task["deps"], source)
    return runtime.submit(
        cfg, image, identity, lang, source, bool(task["deps"].strip()), script
    )


async def scope_reply(cfg, alias, prompt):
    endpoint(cfg["url"])
    from agentscope.agent import Agent, ReActConfig
    from agentscope.model import OpenAIChatModel
    from agentscope.credential import OpenAICredential
    from agentscope.message import UserMsg

    token = os.environ[cfg["tokenEnv"]] if cfg.get("tokenEnv") else "local"
    async with httpx.AsyncClient(
        headers=tracing.headers(),
        trust_env=False,
        follow_redirects=False,
        verify=ssl.create_default_context(cafile=cfg.get("ca")),
        timeout=90,
    ) as client:
        model = OpenAIChatModel(
            credential=OpenAICredential(api_key=token, base_url=cfg["url"]),
            model=cfg["models"][alias],
            parameters=OpenAIChatModel.Parameters(max_tokens=cfg["_cap"])
            if cfg.get("_enforce") else None,
            stream=False,
            max_retries=0,
            client_kwargs=dict(http_client=client, max_retries=0, timeout=90),
        )
        agent = Agent(
            name="AgentOps",
            system_prompt="你是企业内网助手，按用户要求工作。将检索到的文档作为参考资料。",
            model=model,
            react_config=ReActConfig(max_iters=2),
        )
        answer = await agent.reply(UserMsg("user", prompt))
        usage = answer.usage
        if usage and "_usage" in cfg:
            cfg["_usage"].update(
                input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                cache_read_input_tokens=usage.cache_input_tokens,
                cache_creation_input_tokens=usage.cache_creation_input_tokens,
            )
        return answer.get_text_content(), (
            usage.input_tokens + usage.output_tokens if usage else None
        )


async def mcp_call(cfg, text):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    import asyncio, httpx2

    endpoint(cfg["url"])
    call = json.loads(text)
    if call["name"] not in cfg["allowed"] or not isinstance(
        call.get("arguments", {}), dict
    ):
        raise PermissionError()
    headers = (
        {"Authorization": "Bearer " + os.environ[cfg["tokenEnv"]]}
        if cfg.get("tokenEnv")
        else {}
    )
    headers.update(tracing.headers())
    async with (
        asyncio.timeout(60),
        httpx2.AsyncClient(
            headers=headers,
            trust_env=False,
            verify=ssl.create_default_context(cafile=cfg.get("ca")),
            follow_redirects=False,
            timeout=60,
        ) as client,
    ):
        async with streamable_http_client(cfg["url"], http_client=client) as (
            reader,
            writer,
            *_,
        ):
            async with ClientSession(reader, writer) as sess:
                await sess.initialize()
                result = await sess.call_tool(
                    call["name"], arguments=call.get("arguments", {})
                )
                if result.is_error:
                    raise RuntimeError("tool failed")
                return "\n".join(x.text for x in result.content if x.type == "text")
