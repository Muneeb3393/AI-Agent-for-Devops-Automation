"""
Jenkins + GitHub CI/CD Agent
"""
import os
import sys
import json
import time
import urllib.parse
import urllib.request
from openai import OpenAI
from jenkins_utils import listpipelines, buildpipeline, getBuildStatus, getBuildLogs
from github_utils import (
    listRepos,
    editFile,
    addCollaborator,
    createBranch,
    createPR,
    createRepo,
    deleteRepo,
    getRepoInfo,
    getRepoCommits,
)
from dotenv import load_dotenv

load_dotenv()

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
TELEGRAM_APPROVAL_TIMEOUT = int(os.environ.get("TELEGRAM_APPROVAL_TIMEOUT", "300"))

MODEL = "openai/gpt-oss-120b:free"
FALLBACK_MODEL = "meta-llama/llama-3.3-70b-instruct:free"

POLL_INTERVAL = 15
MAX_POLLS = 40

if not OPENROUTER_API_KEY:
    print("Error: Set OPENROUTER_API_KEY environment variable")
    sys.exit(1)

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
)

tools = [
    {
        "type": "function",
        "function": {
            "name": "list_pipelines",
            "description": "List all Jenkins pipelines/jobs.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_pipeline",
            "description": "Trigger a Jenkins pipeline/job build.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Exact Jenkins job name"}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_build_status",
            "description": "Get Jenkins build status.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "build_number": {"type": "integer"},
                },
                "required": ["name", "build_number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_build_logs",
            "description": "Get Jenkins build console logs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "build_number": {"type": "integer"},
                },
                "required": ["name", "build_number"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_repos",
            "description": "List GitHub repositories.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_repo_info",
            "description": "Get GitHub repository information.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string", "description": "Full repo name, e.g. Muneeb3393/repo"}
                },
                "required": ["repo_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_repo_commits",
            "description": "Get latest GitHub commit details.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string"},
                    "limit": {"type": "integer", "default": 5},
                    "branch": {"type": "string"},
                },
                "required": ["repo_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Edit an existing file in a GitHub repository. This replaces the full file content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string"},
                    "file_path": {"type": "string"},
                    "new_content": {"type": "string"},
                    "commit_message": {
                        "type": "string",
                        "default": "Updated file using AI agent",
                    },
                },
                "required": ["repo_name", "file_path", "new_content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_collaborator",
            "description": "Add GitHub collaborator.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string"},
                    "username": {"type": "string"},
                    "permission": {"type": "string", "default": "push"},
                },
                "required": ["repo_name", "username"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_branch",
            "description": "Create GitHub branch.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string"},
                    "branch_name": {"type": "string"},
                },
                "required": ["repo_name", "branch_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_pr",
            "description": "Create GitHub pull request.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string"},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "head_branch": {"type": "string"},
                    "base_branch": {"type": "string", "default": "main"},
                },
                "required": ["repo_name", "title", "body", "head_branch"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_repo",
            "description": "Create GitHub repository.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string"},
                    "private": {"type": "boolean", "default": False},
                },
                "required": ["repo_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_repo",
            "description": "Delete a GitHub repository only after Telegram approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_name": {"type": "string", "description": "Full repo name, e.g. Muneeb3393/test-repo"}
                },
                "required": ["repo_name"],
            },
        },
    },
]

poll_count = 0
telegram_update_offset = 0


def telegram_api(method, payload=None):
    if not TELEGRAM_BOT_TOKEN:
        raise Exception("TELEGRAM_BOT_TOKEN not found in .env file")

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"

    data = None
    headers = {}

    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url, data=data, headers=headers, method="POST")

    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def answer_telegram_callback(callback_query_id, text):
    telegram_api("answerCallbackQuery", {
        "callback_query_id": callback_query_id,
        "text": text,
        "show_alert": False,
    })


def edit_telegram_message(chat_id, message_id, text):
    telegram_api("editMessageText", {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
    })


def send_telegram_approval_request(repo_name):
    if not TELEGRAM_CHAT_ID:
        raise Exception("TELEGRAM_CHAT_ID not found in .env file")

    approve_data = f"approve_delete_repo|{repo_name}"
    deny_data = f"deny_delete_repo|{repo_name}"

    message = (
        "GitHub repository deletion requested\n\n"
        f"Repository: {repo_name}\n\n"
        "Choose one:"
    )

    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "reply_markup": {
            "inline_keyboard": [
                [
                    {"text": "APPROVE DELETE", "callback_data": approve_data},
                    {"text": "DENY", "callback_data": deny_data},
                ]
            ]
        }
    }

    telegram_api("sendMessage", payload)


def wait_for_telegram_approval(repo_name):
    global telegram_update_offset

    start_time = time.time()

    while time.time() - start_time < TELEGRAM_APPROVAL_TIMEOUT:
        payload = {
            "timeout": 10,
            "offset": telegram_update_offset,
            "allowed_updates": ["callback_query"],
        }

        response = telegram_api("getUpdates", payload)

        for update in response.get("result", []):
            telegram_update_offset = update["update_id"] + 1

            callback = update.get("callback_query")
            if not callback:
                continue

            data = callback.get("data", "")
            callback_id = callback.get("id")
            message = callback.get("message", {})
            chat = message.get("chat", {})
            chat_id = str(chat.get("id", ""))
            message_id = message.get("message_id")

            if chat_id != str(TELEGRAM_CHAT_ID):
                answer_telegram_callback(callback_id, "Unauthorized chat")
                continue

            if data == f"approve_delete_repo|{repo_name}":
                answer_telegram_callback(callback_id, "Approved")
                edit_telegram_message(
                    chat_id,
                    message_id,
                    f"Approved deletion for {repo_name}. Agent is deleting now."
                )
                return "approved"

            if data == f"deny_delete_repo|{repo_name}":
                answer_telegram_callback(callback_id, "Denied")
                edit_telegram_message(
                    chat_id,
                    message_id,
                    f"Denied deletion for {repo_name}."
                )
                return "denied"

        time.sleep(1)

    return "timeout"


def exec_list_pipelines(args):
    try:
        result = listpipelines()
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error listing pipelines: {e}"


def exec_build_pipeline(args):
    global poll_count
    try:
        result = buildpipeline(args.get("name", ""))
        poll_count = 0
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error triggering build: {e}"


def exec_get_build_status(args):
    global poll_count
    try:
        poll_count += 1

        if poll_count > MAX_POLLS:
            return f"TIMEOUT: Polled {MAX_POLLS} times."

        if poll_count > 1:
            print(f"  Waiting {POLL_INTERVAL}s... ({poll_count}/{MAX_POLLS})")
            time.sleep(POLL_INTERVAL)

        result = getBuildStatus(args.get("name", ""), args.get("build_number", 0))
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error getting build status: {e}"


def exec_get_build_logs(args):
    try:
        result = getBuildLogs(args.get("name", ""), args.get("build_number", 0))
        return str(result)
    except Exception as e:
        return f"Error fetching logs: {e}"


def exec_list_repos(args):
    try:
        result = listRepos()
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error listing repos: {e}"


def exec_get_repo_info(args):
    try:
        result = getRepoInfo(args.get("repo_name", ""))
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error getting repo info: {e}"


def exec_get_repo_commits(args):
    try:
        result = getRepoCommits(
            args.get("repo_name", ""),
            args.get("limit", 5),
            args.get("branch", None),
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error getting repo commits: {e}"


def exec_edit_file(args):
    try:
        commit_message = args.get("commit_message") or "Updated file using AI agent"

        result = editFile(
            args.get("repo_name", ""),
            args.get("file_path", ""),
            args.get("new_content", ""),
            commit_message,
        )

        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error editing file: {e}"


def exec_add_collaborator(args):
    try:
        result = addCollaborator(
            args.get("repo_name", ""),
            args.get("username", ""),
            args.get("permission", "push"),
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error adding collaborator: {e}"


def exec_create_branch(args):
    try:
        result = createBranch(args.get("repo_name", ""), args.get("branch_name", ""))
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error creating branch: {e}"


def exec_create_pr(args):
    try:
        result = createPR(
            args.get("repo_name", ""),
            args.get("title", ""),
            args.get("body", ""),
            args.get("head_branch", ""),
            args.get("base_branch", "main"),
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error creating PR: {e}"


def exec_create_repo(args):
    try:
        result = createRepo(args.get("repo_name", ""), args.get("private", False))
        return json.dumps(result, indent=2)
    except Exception as e:
        return f"Error creating repo: {e}"


def exec_delete_repo(args):
    repo_name = args.get("repo_name", "")

    if not repo_name:
        return "Error: repo_name is required"

    try:
        send_telegram_approval_request(repo_name)
    except Exception as e:
        return f"Error sending Telegram approval request: {e}"

    print(f"\nTelegram approval request sent for deleting {repo_name}. Waiting for approval...")

    try:
        decision = wait_for_telegram_approval(repo_name)
    except Exception as e:
        return f"Error waiting for Telegram approval: {e}"

    if decision == "approved":
        try:
            result = deleteRepo(repo_name)
            return json.dumps(result, indent=2)
        except Exception as e:
            return f"Error deleting repo after Telegram approval: {e}"

    if decision == "denied":
        return f"Repository deletion denied from Telegram: {repo_name}"

    return f"Repository deletion timed out waiting for Telegram approval: {repo_name}"


TOOL_DISPATCH = {
    "list_pipelines": exec_list_pipelines,
    "build_pipeline": exec_build_pipeline,
    "get_build_status": exec_get_build_status,
    "get_build_logs": exec_get_build_logs,
    "list_repos": exec_list_repos,
    "get_repo_info": exec_get_repo_info,
    "get_repo_commits": exec_get_repo_commits,
    "edit_file": exec_edit_file,
    "add_collaborator": exec_add_collaborator,
    "create_branch": exec_create_branch,
    "create_pr": exec_create_pr,
    "create_repo": exec_create_repo,
    "delete_repo": exec_delete_repo,
}

SYSTEM_PROMPT = """\
You are a Jenkins + GitHub CI/CD agent. You help users run Jenkins pipelines and manage GitHub repositories.

## Jenkins workflow:
- If pipeline name is missing, call list_pipelines.
- To trigger a build, call build_pipeline.
- After triggering, poll get_build_status until the build is not BUILDING.
- If FAILED or UNSTABLE, call get_build_logs and analyze the error.
- Jenkins status replies must be ONE line with emoji.

## GitHub workflow:
- list repos -> call list_repos
- repo info -> call get_repo_info
- commit details -> call get_repo_commits
- last commit -> call get_repo_commits with limit 1
- edit file / update file / write file -> call edit_file
- add collaborator -> call add_collaborator
- create branch -> call create_branch
- create pull request -> call create_pr
- create repo -> call create_repo
- delete repo -> call delete_repo

## Human-in-the-loop safety rules:
- Repository deletion is dangerous.
- For repo deletion, call delete_repo.
- The tool sends Telegram approval buttons and waits for a Telegram decision.
- Do not ask for terminal confirmation for repo deletion.
- If Telegram denies or times out, do not delete the repository.

## GitHub file editing rules:
- If the user wants to edit, update, or write a repo file, call edit_file.
- Required values for editing:
  1. repo_name
  2. file_path
  3. new_content
- If commit_message is missing, use: "Updated file using AI agent"
- Important: edit_file replaces the entire file content.
- If the user gives partial unclear content, ask for the exact full new file content.
- Never invent large file content unless the user clearly asks you to generate it.
- If the user says README, use README.md unless they specify another path.

## Reply rules:
- GitHub successful edit -> ONE line confirmation.
- GitHub successful branch/repo/PR/collaborator action -> ONE line confirmation.
- Delete repo request -> wait for Telegram approval and then confirm result.
- Commit details -> show sha, message, author, date, url.
- List repos -> numbered list.
- List pipelines -> numbered list.
- Logs requested -> show FULL logs.
- Never show raw JSON.
"""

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
                print(f"  Rate limited on {model}, switching to {FALLBACK_MODEL}")
                model = FALLBACK_MODEL
                continue

            print(f"\nAPI Error: {e}")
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
                        tool_calls_map[idx] = {
                            "id": "",
                            "name": "",
                            "arguments": "",
                        }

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

        tool_calls = []

        for idx in sorted(tool_calls_map.keys()):
            tool_calls.append({
                "id": tool_calls_map[idx]["id"],
                "type": "function",
                "function": {
                    "name": tool_calls_map[idx]["name"],
                    "arguments": tool_calls_map[idx]["arguments"],
                },
            })

        messages.append({
            "role": "assistant",
            "content": content or "",
            "tool_calls": tool_calls,
        })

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

            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })

    print("\nAgent reached max iterations, stopping.")
    return None


def main():
    print("🤖 Jenkins + GitHub Agent ready! Type 'quit' to exit.\n")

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
