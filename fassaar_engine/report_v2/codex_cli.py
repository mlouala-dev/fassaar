"""Read-only, ephemeral Codex CLI transport."""
import json, os, shutil, subprocess, tempfile
from pathlib import Path


class ProviderError(RuntimeError):
    pass


def _codex_executable(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise ProviderError("Codex CLI missing. Install it or set --codex-path.")
    # Avoid cmd.exe argument re-parsing and a lingering npm child on timeout.
    if os.name == "nt" and Path(path).suffix.lower() in {".cmd", ".bat"}:
        npm = Path(path).parent / "node_modules/@openai/codex"
        binary = next(npm.glob("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"), None)
        if not binary:
            raise ProviderError("Set --codex-path to the native codex.exe.")
        return str(binary)
    return os.path.abspath(path)


def _codex(args, prompt: str, output_schema: dict) -> str:
    exe = _codex_executable(args.codex_path)
    with tempfile.TemporaryDirectory(prefix="fassaar-") as directory:
        schema = Path(directory) / "schema.json"
        output = Path(directory) / "titles.json"
        schema.write_text(json.dumps(output_schema), encoding="utf-8")
        command = [
            exe,
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--model",
            args.openai_model,
            "-c",
            f'model_reasoning_effort="{args.reasoning_effort}"',
            "-c",
            'approval_policy="never"',
            *(["-c", 'service_tier="fast"'] if getattr(args, "codex_fast", False) else []),
            "-c",
            'forced_login_method="chatgpt"',
            "--output-schema",
            str(schema),
            "--output-last-message",
            str(output),
            "-",
        ]
        # Project dotenv may contain an API key. Never silently switch billing modes.
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() not in {"OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OLLAMA_API_KEY"}
        }
        try:
            result = subprocess.run(
                command,
                cwd=directory,
                input=prompt.encode("utf-8"),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=args.openai_timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProviderError(f"Codex could not finish ({type(exc).__name__}).") from exc
        if result.returncode or not output.is_file():
            # CLI diagnostics can echo the entire prompt.
            reason = "check login, model and CLI version"
            if any(
                key in result.stderr.lower() for key in (b"usage limit", b"quota", b"rate limit")
            ):
                reason = "usage limit reached"
            raise ProviderError(f"Codex failed ({result.returncode}), {reason}.")
        return output.read_text(encoding="utf-8-sig")
