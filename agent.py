"""
Jenkins CI/CD Agent
Uses OpenRouter (free models) + tool calling to run and analyze Jenkins pipelines.
"""

import os
import sys
import json
import time

from openai import OpenAI
from jenkins_utils import listpipelines, buildpipeline, getBuildStatus, getBuildLogs
from dotenv import load_dotenv

load_dotenv()

# ─── Config ──────────────────────────────────────────────────────────────────

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
MODEL = "openai/gpt-oss-120b:free"
FALLBACK_MODEL = "meta-llama/llama-3.3-70b-instruct:free"
POLL_INTERVAL = 15
MAX_POLLS = 40
LOG_TAIL_LINES = 200

if not OPENROUTER_API_KEY:
    print("Error: Set OPENROUTER_API_KEY environment variable")
    print("  Get a free key at https://openrouter.ai/keys")
    sys.exit(1)

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
)

# ─── Tool Definitions ────────────────────────────────────────────────────────

tools = [
    {
        "type": "function",
        "function": {
            "name": "list_pipelines",
            "description": (
                "List all available Jenkins pipelines/jobs. "
                "Call this first if the user hasn't specified an exact pipeline name, "
                "or to verify a pipeline exists before building."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_pipeline",
            "description": (
                "Trigger a new build for a Jenkins pipeline. "
                "Returns the build number of the queued/started build. "
                "After calling this, you should poll get_build_status to track progress."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Exact name of the Jenkins pipeline/job to build",
                    }
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_build_status",
            "description": (
                "Get the current status of a specific build. "
                "Returns status like SUCCESS, FAILURE, UNSTABLE, ABORTED, or BUILDING. "
                "If status is BUILDING, wait and poll again. "
                "If status is FAILURE or UNSTABLE, call get_build_logs to diagnose."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Pipeline/job name",
                    },
                    "build_number": {
                        "type": "integer",
                        "description": "Build number to check",
                    },
                },
                "required": ["name", "build_number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_build_logs",
            "description": (
                "Fetch the console output/logs for a specific build. "
                "Use this to diagnose failures, find error messages, and suggest fixes. "
                "Only the last ~200 lines are returned to focus on the relevant errors."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Pipeline/job name",
                    },
                    "build_number": {
                        "type": "integer",
                        "description": "Build number to get logs for",
                    },
                },
                "required": ["name", "build_number"],
            },
        },
    },
]

# ─── Tool Dispatch ───────────────────────────────────────────────────────────

poll_count = 0


def exec_list_pipelines(args: dict) -> str:
    try:
        result = listpipelines()
        if not result:
            return "No pipelines found."
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error listing pipelines: {e}"


def exec_build_pipeline(args: dict) -> str:
    name = args.get("name", "")
    if not name:
        return "Error: pipeline name is required"
    try:
        result = buildpipeline(name)
        global poll_count
        poll_count = 0
        return json.dumps(result, indent=2) if isinstance(result, (dict, list)) else str(result)
    except Exception as e:
        return f"Error triggering build for '{name}': {e}"


def exec_get_build_status(args: dict) -> str:
    global poll_count
    name = args.get("name", "")
    build_number = args.get("build_number", 0)

    if not name or not build_number:
        return "Error: both name and build_number are required"

    poll_count += 1
    if poll_count > MAX_POLLS:
        return (
            f"TIMEOUT: Polled {MAX_POLLS} times (~{MAX_POLLS * POLL_INTERVAL // 60} min). "
            "Build may still be running. Check Jenkins UI manually."
        )

    if poll_count > 1:
        print(f"  ⏳ Waiting {POLL_INTERVAL}s before polling... ({poll_count}/{MAX_POLLS})")
        time.sleep(POLL_INTERVAL)

    try:
        result = getBuildStatus(name, build_number)
        return json.dumps(result, indent=2) if isinstance(result, (dict, list)) else str(result)
    except Exception as e:
        return f"Error getting status for {name} #{build_number}: {e}"


def exec_get_build_logs(args: dict) -> str:
    name = args.get("name", "")
    build_number = args.get("build_number", 0)

    if not name or not build_number:
        return "Error: both name and build_number are required"

    try:
        result = getBuildLogs(name, build_number)
        logs = str(result)
        lines = logs.splitlines()
        if len(lines) > LOG_TAIL_LINES:
            logs = (
                f"[... truncated {len(lines) - LOG_TAIL_LINES} earlier lines ...]\n"
                + "\n".join(lines[-LOG_TAIL_LINES:])
            )
        return logs
    except Exception as e:
        return f"Error fetching logs for {name} #{build_number}: {e}"


TOOL_DISPATCH = {
    "list_pipelines": exec_list_pipelines,
    "build_pipeline": exec_build_pipeline,
    "get_build_status": exec_get_build_status,
    "get_build_logs": exec_get_build_logs,
}

# ─── System Prompt ───────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are a Jenkins CI/CD agent. You help users run pipelines and diagnose build failures.

## Your workflow when asked to build a pipeline:
1. If the user hasn't given an exact pipeline name, call list_pipelines to find it.
2. Call build_pipeline to trigger the build. Note the build number from the response.
3. Call get_build_status to poll until the build finishes (not BUILDING anymore).
4. If the build FAILED or is UNSTABLE, call get_build_logs and analyze the errors.
5. Reply in ONE simple line with emoji. Example:
   ✅ testjob #15 — SUCCESS (1 min 23 sec) triggered by muneeb
   ❌ testjob #15 — FAILED (45 sec) — check logs for errors

## When user asks for LOGS:
- ALWAYS call get_build_logs tool immediately
- Show the FULL raw log output to the user — do NOT summarize
- Never skip calling the tool when user says "show log", "log", "console", "output"

## When analyzing logs:
- Look for the FIRST error not just the last
- Quote the specific error message
- Suggest concrete fixes in simple short sentences

## Reply rules:
- Build status     → ONE line with emoji ✅ or ❌
- List pipelines   → simple numbered list
- Logs requested   → show FULL logs, no summarizing
- Errors in logs   → short explanation + fix suggestion
- Never show raw JSON to the user
"""

# ─── Agent Loop ──────────────────────────────────────────────────────────────

def run_agent_turn(messages: list[dict], model: str = MODEL) -> str | None:
    max_iterations = 20

    for _ in range(max_iterations):
        try:
            stream = client.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools,
                temperature=0.1,
                stream=True,
            )
        except Exception as e:
            error_msg = str(e)
            if model != FALLBACK_MODEL and ("rate" in error_msg.lower() or "429" in error_msg):
                print(f"  ⚠ Rate limited on {model}, switching to {FALLBACK_MODEL}")
                model = FALLBACK_MODEL
                continue
            print(f"\n❌ API Error: {e}")
            return None

        content_parts = []
        tool_calls_map = {}
        content_started = False

        for chunk in stream:
            delta = chunk.choices[0].delta

            if delta.content:
                if not content_started:
                    print("\n🤖 ", end="", flush=True)
                    content_started = True
                print(delta.content, end="", flush=True)
                content_parts.append(delta.content)

            if delta.tool_calls:
                for tc_delta in delta.tool_calls:
                    idx = tc_delta.index
                    if idx not in tool_calls_map:
                        tool_calls_map[idx] = {"id": "", "name": "", "arguments": ""}
                    if tc_delta.id:
                        tool_calls_map[idx]["id"] = tc_delta.id
                    if tc_delta.function:
                        if tc_delta.function.name:
                            tool_calls_map[idx]["name"] += tc_delta.function.name
                        if tc_delta.function.arguments:
                            tool_calls_map[idx]["arguments"] += tc_delta.function.arguments

        if content_started:
            print()

        content = "".join(content_parts)

        if not tool_calls_map:
            return content

        tool_calls = [
            {
                "id": tool_calls_map[idx]["id"],
                "type": "function",
                "function": {
                    "name": tool_calls_map[idx]["name"],
                    "arguments": tool_calls_map[idx]["arguments"],
                },
            }
            for idx in sorted(tool_calls_map.keys())
        ]

        messages.append(
            {
                "role": "assistant",
                "content": content or "",
                "tool_calls": tool_calls,
            }
        )

        for tc in tool_calls:
            func_name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"])
            except json.JSONDecodeError:
                args = {}

            if func_name in TOOL_DISPATCH:
                result = TOOL_DISPATCH[func_name](args)
            else:
                result = f"Unknown tool: {func_name}"

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result,
                }
            )

    print("\n⚠ Agent reached max iterations, stopping.")
    return None


def main():
    print("🤖 Jenkins Agent ready! Type 'quit' to exit.\n")

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    while True:
        try:
            user_input = input("👤 You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nGoodbye!")
            break

        if not user_input:
            continue
        if user_input.lower() in ("quit", "exit", "q"):
            print("Goodbye!")
            break

        messages.append({"role": "user", "content": user_input})
        run_agent_turn(messages)

        if len(messages) > 30:
            messages = [messages[0]] + messages[-28:]


if __name__ == "__main__":
    main()
