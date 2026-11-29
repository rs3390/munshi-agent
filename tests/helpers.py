"""Shared test fixtures: a throwaway brain with a real git remote."""

import os
import subprocess
import tempfile
from pathlib import Path

REQUESTS_HEADER = "# Requests\n\n## Queue\n\n"

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(repo, *args):
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=GIT_ENV
    )
    if done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {done.stderr}")
    return done.stdout


class BrainFixture:
    """A bare 'GitHub', and a clone of it on the branch agent, the agent's own."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.remote = base / "remote.git"
        self.brain = base / "brain"
        self.state_dir = base / "state"

        subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True, env=GIT_ENV
        )
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.brain)], check=True, env=GIT_ENV,
                       capture_output=True)
        git(self.brain, "config", "user.name", "Bob")
        git(self.brain, "config", "user.email", "bob@example.invalid")
        git(self.brain, "checkout", "-q", "-b", "main")

        self.write(".gitignore", "inbox/\n")
        self.write("AI_INSTRUCTIONS.md", "# Rules for large assistants\n")
        self.write("agent/requests.md", REQUESTS_HEADER)
        self.write("agent/AGENT_INSTRUCTIONS.md", "# Agent instructions (Pi)\n\nYou are Bob.\n")
        self.write(
            "knowledge/topics/agentic-workflows.md",
            "---\ntype: topic\ntags: [agents, automation, workflow-secret-tag]\ntakeaway_status: complete\n---\n\n"
            "# Agentic workflows\n\n## What I mean by it\n\nA workflow where a model decides the next step, "
            "inside limits that code sets. Not a chatbot.\n\n"
            "## My takeaway\n\nSell the boring step, not the autonomy. A plant manager buys forty minutes\n"
            "back per alarm. She does not buy an agent.\n",
        )
        self.write("startup/context.md", "# Context\n\n## Stage\n\nIdea stage. Fifteen interviews planned.\n")
        git(self.brain, "add", "-A")
        git(self.brain, "commit", "-q", "-m", "initial")
        git(self.brain, "push", "-q", "origin", "main")
        git(self.brain, "checkout", "-q", "-b", "agent")
        git(self.brain, "push", "-q", "-u", "origin", "agent")

    def write(self, relative, text):
        path = self.brain / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def read(self, relative):
        return (self.brain / relative).read_text(encoding="utf-8")

    def remote_file(self, branch, relative):
        return git(self.remote, "show", f"{branch}:{relative}")

    def remote_log(self, branch):
        return git(self.remote, "log", "--format=%s", branch).split("\n")

    def cleanup(self):
        self._tmp.cleanup()
