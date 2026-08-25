import os
import subprocess
from datetime import datetime
from typing import Dict, Tuple
from dotenv import load_dotenv

# Load environment variables (e.g., GITHUB_TOKEN, REPO_URL) if configured
load_dotenv()

TARGET_REPO_URL = os.getenv("GITHUB_REPO_URL", "https://github.com/ibiii786/Marketplace_bot.git")


def run_git_command(command_args: list[str], cwd: str = ".") -> Tuple[bool, str]:
    """
    Executes a git command via subprocess defensively.
    Returns (success_boolean, output_or_error_message).
    """
    try:
        result = subprocess.run(
            ["git"] + command_args,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            return True, result.stdout.strip()
        else:
            return False, result.stderr.strip() or result.stdout.strip()
    except FileNotFoundError:
        return False, "Git executable not found in system PATH."
    except Exception as e:
        return False, f"Unexpected error executing git {command_args}: {e}"


def is_git_repo(repo_path: str = ".") -> bool:
    """
    Checks whether the current directory is an initialized Git repository.
    """
    success, _ = run_git_command(["rev-parse", "--is-inside-work-tree"], cwd=repo_path)
    return success


def init_repository_if_needed(repo_path: str = ".") -> Tuple[bool, str]:
    """
    Initializes a git repo if not already initialized, setting up the main branch.
    """
    if not is_git_repo(repo_path):
        success, msg = run_git_command(["init", "-b", "main"], cwd=repo_path)
        if not success:
            # Fallback for older git versions
            run_git_command(["init"], cwd=repo_path)
            run_git_command(["branch", "-M", "main"], cwd=repo_path)
        return True, "Git repository initialized."
    return True, "Git repository already initialized."


def sync_repository(
    commit_message: str = "",
    repo_path: str = ".",
    branch: str = "main",
) -> Dict[str, any]:
    """
    Automates staging data and assets, committing changes, and pushing upstream.
    Stages:
        - data/
        - assets/
    Commit Message:
        Defaults to timestamped message if empty.
    Push:
        Pushes to origin <branch>.

    Returns dictionary with:
        {
            "success": bool,
            "message": str,
            "details": str
        }
    """
    if not commit_message or not commit_message.strip():
        commit_message = f"Auto-sync scraped data and assets [{datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC]"

    logs = []

    # 1. Ensure git repo exists
    if not is_git_repo(repo_path):
        init_ok, init_msg = init_repository_if_needed(repo_path)
        logs.append(init_msg)
        if not init_ok:
            return {
                "success": False,
                "message": "Failed to initialize local Git repository.",
                "details": "\n".join(logs),
            }

    # 2. Stage modified files in data/ and assets/
    stage_targets = ["data", "assets"]
    for target in stage_targets:
        if os.path.exists(os.path.join(repo_path, target)):
            add_ok, add_msg = run_git_command(["add", target], cwd=repo_path)
            if not add_ok:
                logs.append(f"Warning: Failed to stage {target}: {add_msg}")
            else:
                logs.append(f"Staged {target}/ successfully.")

    # 3. Check status to see if there are staged changes
    status_ok, status_msg = run_git_command(["status", "--porcelain"], cwd=repo_path)
    if status_ok and not status_msg.strip():
        return {
            "success": True,
            "message": "No new changes to commit in data/ or assets/.",
            "details": "\n".join(logs),
        }

    # 4. Commit changes
    commit_ok, commit_msg = run_git_command(["commit", "-m", commit_message], cwd=repo_path)
    if not commit_ok:
        logs.append(f"Commit failed: {commit_msg}")
        return {
            "success": False,
            "message": f"Git commit failed: {commit_msg}",
            "details": "\n".join(logs),
        }
    logs.append(f"Committed: {commit_message}")

    # 5. Push upstream
    push_ok, push_msg = run_git_command(["push", "origin", branch], cwd=repo_path)
    if not push_ok:
        logs.append(f"Push notice: {push_msg}")
        return {
            "success": False,
            "message": f"Committed locally, but git push to origin/{branch} failed (check remote/credentials): {push_msg}",
            "details": "\n".join(logs),
        }

    logs.append("Pushed changes to origin successfully.")
    return {
        "success": True,
        "message": "Successfully staged, committed, and pushed data & assets to GitHub.",
        "details": "\n".join(logs),
    }
