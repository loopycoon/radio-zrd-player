"""Refresh the generated commit section without touching manual release notes."""
import subprocess
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf-8").strip()


def main():
    path = Path("CHANGELOG.md")
    marker = "<!-- commits -->"
    notes = path.read_text(encoding="utf-8").partition(marker)[0].rstrip()
    tags = git("tag", "--merged", "HEAD", "--list", "v[0-9]*", "--sort=-version:refname")
    scope = tags.splitlines()[0] + "..HEAD" if tags else "HEAD"
    commits = git("log", "--no-merges", "--format=%h %s", scope, "--", "apps", "services",
                  "infra", "tests", "migrations", "config", "scripts", ".github", "compose.yaml")
    section = [marker, "### Изменения кода со времени последнего релиза", ""]
    for line in commits.splitlines():
        sha, _, title = line.partition(" ")
        title = title.replace("<", "&lt;").replace(">", "&gt;").replace("`", "'")
        section.append(f"- `{sha}` {title}")
    path.write_text(notes + "\n\n" + "\n".join(section) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
