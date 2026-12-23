import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sic_escrow_adk import SicSafetyConfig, build_adk_function_tools, build_sic_adk_agent

try:
    from typing import AsyncGenerator
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_request import LlmRequest
    from google.adk.models.llm_response import LlmResponse
    from google.adk.runners import InMemoryRunner
    from google.genai import types
    HAS_ADK = True
except ImportError:
    HAS_ADK = False

if HAS_ADK:
    class DeterministicSicLlm(BaseLlm):
        model: str = "deterministic-sic-adk"
        tool_name: str = ""
        tool_args: dict = {}
        captured: dict = {}

        async def generate_content_async(
            self, llm_request: LlmRequest, stream: bool = False
        ) -> AsyncGenerator[LlmResponse, None]:
            done = 0
            for c in llm_request.contents or []:
                for p in c.parts or []:
                    if getattr(p, "function_response", None) is not None:
                        done += 1
                        self.captured = dict(p.function_response.response or {})
            if done == 0:
                part = types.Part.from_function_call(name=self.tool_name, args=self.tool_args)
                yield LlmResponse(content=types.Content(role="model", parts=[part]))
            else:
                yield LlmResponse(content=types.Content(role="model", parts=[types.Part.from_text(text="OK")]))


async def handle_one(req: dict) -> dict:
    cfg = SicSafetyConfig.from_env(req["env"])
    role = req["role"]
    tname = req["toolName"]
    targs = req["toolArgs"]
    if HAS_ADK:
        llm = DeterministicSicLlm(tool_name=tname, tool_args=targs)
        agent = build_sic_adk_agent(cfg, role=role, model=llm, repo_root=str(ROOT))
        runner = InMemoryRunner(agent=agent, app_name="sic_escrow_adk_e2e")
        try:
            await runner.run_debug(f"Invoke {tname}", quiet=True)
            out = dict(llm.captured)
            out["_adkRunner"] = True
            return out
        finally:
            await runner.close()
    tools = {fn.__name__: fn for fn in build_adk_function_tools(cfg, role=role, repo_root=str(ROOT))}
    out = dict(tools[tname](**targs))
    out["_adkRunner"] = False
    return out


def main() -> None:
    while True:
        raw = sys.stdin.readline()
        if not raw:
            break
        s = raw.strip()
        if not s:
            continue
        req = json.loads(s)
        try:
            res = asyncio.run(handle_one(req))
            sys.stdout.write("__ADK_JSON__" + json.dumps({"ok": True, "res": res}) + "\n")
        except Exception as exc:
            sys.stdout.write("__ADK_JSON__" + json.dumps({"ok": False, "err": str(exc)}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
