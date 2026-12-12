from pathlib import Path
import os
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def test_wsl_override_uses_strict_manifest_and_propagates_push_failure(tmp_path):
    tools=tmp_path/'bin';tools.mkdir()
    repo=tmp_path/'repo';repo.mkdir()
    calls=tmp_path/'calls.log'
    scripts={
        'curl':'#!/bin/bash\nexit 0\n',
        'git':'#!/bin/bash\nif [ "$1" = status ]; then echo " M index.html"; fi\nif [ "$1" = push ]; then exit 23; fi\nexit 0\n',
        'python3':'#!/bin/bash\necho "$*" >> "$CALLS_PATH"\nif [[ "$*" == *publish_daily_report.py* ]]; then exit 23; fi\nexit 0\n',
    }
    for name,text in scripts.items():
        path=tools/name;path.write_text(text);path.chmod(0o755)
    source=(ROOT/'src/auto_collect/run_daily.sh').read_text()
    runner=tmp_path/'run_daily.sh'
    runner.write_text(source.replace('PROJECT_DIR="/mnt/c/develop/ai-news-site"',f'PROJECT_DIR="{repo}"'))
    result=subprocess.run(['bash',str(runner),'daily'],env={**os.environ,'PATH':str(tools)+os.pathsep+os.environ['PATH'],'CALLS_PATH':str(calls)},capture_output=True,text=True)
    assert result.returncode==23
    commands=calls.read_text()
    assert 'publish_daily_report.py' in commands
    assert commands.count('--edition extended') == 2 and commands.count('--date ') == 2
    assert 'export TZ=Asia/Tokyo' in source
    assert '--require-quality' in commands and '--push' in commands
    assert 'git add -A' not in source


def test_wsl_ollama_healthcheck_uses_ipv4_loopback():
    text=(ROOT/'src/auto_collect/run_daily.sh').read_text(encoding='utf-8')
    assert 'http://localhost:11434' not in text
    assert '127.0.0.1:11434' in text


def test_windows_override_selects_nvidia_only_after_confirmation():
    text=(ROOT/'scripts/run_daily_override.ps1').read_text(encoding='utf-8')
    assert 'src.auto_collect.provider_selection' in text
    assert 'LLM provider selection failed; using ollama.' in text
    assert 'StartsWith("nvapi-"' not in text
