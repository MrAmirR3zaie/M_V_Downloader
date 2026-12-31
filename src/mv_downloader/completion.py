"""Shell completion scripts for bash, zsh and fish."""

from __future__ import annotations

COMMANDS = (
    "music", "video", "playlist", "channel", "subtitles", "translate-subs", "preview",
    "clip", "gif", "live", "chapters", "thumbnail", "search", "formats", "lyrics",
    "comments", "transcript", "summarize", "suggest", "search-subs", "batch", "queue",
    "chunks", "concat", "edit", "history", "info", "config", "plugins", "vault",
    "completion", "update", "doctor", "health", "report-issue", "pick", "gui", "serve",
    "menu",
)

OPTIONS = (
    "--output-dir", "--proxy", "--proxies", "--user-agents", "--retries", "--rate-limit",
    "--cookies-from-browser", "--cookiefile", "--ffmpeg-location", "--history-file",
    "--dry-run", "--no-progress", "--max-filesize", "--no-resume", "--notify-system",
    "--telegram", "--json", "--quiet", "--verbose", "--lang", "--version", "--help",
)


def completion_script(shell: str, program: str = "mv-downloader") -> str:
    """Return the completion script text for *shell* (bash, zsh or fish)."""
    shell = (shell or "").strip().lower()
    commands = " ".join(COMMANDS)
    options = " ".join(OPTIONS)
    func = program.replace("-", "_")
    if shell == "bash":
        return (
            f"# bash completion for {program}\n"
            f"_{func}_complete() {{\n"
            f"  local cur=\"${{COMP_WORDS[COMP_CWORD]}}\"\n"
            f"  COMPREPLY=( $(compgen -W \"{commands} {options}\" -- \"$cur\") )\n"
            f"}}\n"
            f"complete -F _{func}_complete {program}\n"
        )
    if shell == "zsh":
        return (
            f"#compdef {program}\n"
            f"# zsh completion for {program}\n"
            f"_{func}() {{\n"
            f"  local -a commands\n"
            f"  commands=({' '.join(COMMANDS)})\n"
            f"  _describe 'command' commands\n"
            f"}}\n"
            f"compdef _{func} {program}\n"
        )
    if shell == "fish":
        lines = [f"# fish completion for {program}"]
        for command in COMMANDS:
            lines.append(
                f"complete -c {program} -n '__fish_use_subcommand' -a {command}"
            )
        for option in OPTIONS:
            name = option.lstrip("-")
            lines.append(f"complete -c {program} -l {name}")
        return "\n".join(lines) + "\n"
    raise ValueError(f"Unsupported shell {shell!r}. Use bash, zsh or fish.")


__all__ = ["completion_script", "COMMANDS", "OPTIONS"]
