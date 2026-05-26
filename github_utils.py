from github import Github, Auth
from dotenv import load_dotenv
import os

load_dotenv()


def get_client():
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise Exception("GITHUB_TOKEN not found in .env file!")

    auth = Auth.Token(token)
    return Github(auth=auth)


def listRepos():
    g = get_client()
    repos = g.get_user().get_repos()
    return [repo.full_name for repo in repos]


def editFile(repo_name, file_path, new_content, commit_message, branch=None):
    g = get_client()
    repo = g.get_repo(repo_name)

    target_branch = branch or repo.default_branch

    try:
        contents = repo.get_contents(file_path, ref=target_branch)

        repo.update_file(
            path=contents.path,
            message=commit_message,
            content=new_content,
            sha=contents.sha,
            branch=target_branch
        )

        return {
            "status": "updated",
            "file": file_path,
            "repo": repo_name,
            "branch": target_branch
        }

    except Exception as e:
        if "404" not in str(e):
            raise e

        repo.create_file(
            path=file_path,
            message=commit_message,
            content=new_content,
            branch=target_branch
        )

        return {
            "status": "created",
            "file": file_path,
            "repo": repo_name,
            "branch": target_branch
        }


def addCollaborator(repo_name, username, permission="push"):
    g = get_client()
    repo = g.get_repo(repo_name)

    repo.add_to_collaborators(username, permission=permission)

    return {
        "status": "added",
        "user": username,
        "repo": repo_name,
        "permission": permission
    }


def createBranch(repo_name, branch_name, source_branch=None):
    g = get_client()
    repo = g.get_repo(repo_name)

    base_branch = source_branch or repo.default_branch
    source = repo.get_branch(base_branch)

    repo.create_git_ref(
        ref=f"refs/heads/{branch_name}",
        sha=source.commit.sha
    )

    return {
        "status": "created",
        "branch": branch_name,
        "source_branch": base_branch,
        "repo": repo_name
    }


def createPR(repo_name, title, body, head_branch, base_branch=None):
    g = get_client()
    repo = g.get_repo(repo_name)

    target_base = base_branch or repo.default_branch

    pr = repo.create_pull(
        title=title,
        body=body,
        head=head_branch,
        base=target_base
    )

    return {
        "status": "created",
        "pr_number": pr.number,
        "title": title,
        "url": pr.html_url
    }


def createRepo(repo_name, private=False):
    g = get_client()
    user = g.get_user()

    repo = user.create_repo(repo_name, private=private)

    return {
        "status": "created",
        "repo": repo.full_name
    }


def deleteRepo(repo_name):
    g = get_client()
    repo = g.get_repo(repo_name)
    full_name = repo.full_name

    repo.delete()

    return {
        "status": "deleted",
        "repo": full_name
    }


def getRepoInfo(repo_name):
    g = get_client()
    repo = g.get_repo(repo_name)

    return {
        "name": repo.full_name,
        "description": repo.description,
        "stars": repo.stargazers_count,
        "forks": repo.forks_count,
        "private": repo.private,
        "default_branch": repo.default_branch
    }


def getRepoCommits(repo_name, limit=5, branch=None):
    g = get_client()
    repo = g.get_repo(repo_name)

    if branch:
        commits = repo.get_commits(sha=branch)
    else:
        commits = repo.get_commits()

    commit_list = []

    for commit in commits[:limit]:
        commit_list.append({
            "sha": commit.sha[:7],
            "full_sha": commit.sha,
            "message": commit.commit.message,
            "author": commit.commit.author.name,
            "date": commit.commit.author.date.strftime("%Y-%m-%d %H:%M:%S"),
            "url": commit.html_url
        })

    return commit_list


def getLastCommit(repo_name, branch=None):
    commits = getRepoCommits(repo_name, limit=1, branch=branch)

    if not commits:
        return None

    return commits[0]
