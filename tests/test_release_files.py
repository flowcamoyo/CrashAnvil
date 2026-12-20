import re
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_start_batch_changes_to_repo_directory_and_runs_main():
    script_path = ROOT / "start.bat"
    assert script_path.is_file(), "start.bat must exist at the repository root"
    script = script_path.read_text(encoding="utf-8").lower()
    assert 'cd /d "%~dp0"' in script
    assert 'if exist ".venv\\scripts\\python.exe"' in script
    assert '".venv\\scripts\\python.exe" main.py' in script
    assert "python main.py" in script
    assert re.search(r"exit\s+/b\s+%errorlevel%", script)


def test_requirements_cover_runtime_and_test_dependencies():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    names = {
        re.split(r"[<>=~!;\[]", line.strip(), maxsplit=1)[0].replace("_", "-")
        for line in requirements.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert {"fastapi", "playwright", "uvicorn", "websockets", "pywebview", "pyinstaller", "pillow", "pytest"} <= names


def test_crashanvil_public_names_and_packaging_assets_exist():
    assert (ROOT / "crashanvil_cli.py").is_file()
    assert not (ROOT / "fuzzforge_cli.py").exists()
    assert (ROOT / "skill" / "crashanvil" / "SKILL.md").is_file()
    assert not (ROOT / "skill" / "fuzzforge").exists()
    assert (ROOT / "assets" / "icon.ico").is_file()
    assert (ROOT / "build_exe.bat").is_file()
    assert "CrashAnvil" in (ROOT / "src" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "CrashAnvil" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "crashanvil.sqlite3" in (ROOT / "src" / "ui" / "launcher.py").read_text(encoding="utf-8")


def test_crashanvil_icon_contains_required_windows_sizes_and_brand_colors():
    from PIL import Image

    icon = Image.open(ROOT / "assets" / "icon.ico")
    required_sizes = {(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)}
    assert required_sizes <= set(icon.info["sizes"])
    for width, height in required_sizes:
        pixels = icon.ico.getimage((width, height)).convert("RGBA")
        opaque = [pixel[:3] for pixel in pixels.get_flattened_data() if pixel[3] > 240]
        assert any(max(abs(channel - color) for channel, color in zip(pixel, (24, 23, 21))) <= 8 for pixel in opaque)
        assert any(max(abs(channel - color) for channel, color in zip(pixel, (245, 158, 11))) <= 8 for pixel in opaque)


@pytest.mark.parametrize("marker_contents", ["", "invalid", "1", "0 0 extra", "0 0 extra more", "1 1\n0 0", "1 1\n ", "0\t0\n"])
def test_build_script_refuses_corrupt_publish_marker_without_touching_bundle(tmp_path, marker_contents):
    source_script = ROOT / "build_exe.bat"
    test_script = tmp_path / "build_exe.bat"
    test_script.write_bytes(b"@echo on\r\n" + source_script.read_bytes())
    (tmp_path / "CrashAnvil.publish").write_text(marker_contents, encoding="ascii")
    (tmp_path / "CrashAnvil.exe").write_bytes(b"current exe")
    (tmp_path / "_internal" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal" / "runtime.dll").write_bytes(b"current runtime")

    result = subprocess.run(
        ["cmd", "/c", str(test_script), "--recover-only"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert (tmp_path / "CrashAnvil.publish").exists()
    assert (tmp_path / "CrashAnvil.exe").read_bytes() == b"current exe"
    assert (tmp_path / "_internal" / "runtime.dll").read_bytes() == b"current runtime"


@pytest.mark.parametrize("invalid_backup", ["CrashAnvil.exe.previous", "_internal.previous"])
def test_build_script_validates_backup_types_before_touching_bundle(tmp_path, invalid_backup):
    source_script = ROOT / "build_exe.bat"
    test_script = tmp_path / "build_exe.bat"
    test_script.write_bytes(b"@echo on\r\n" + source_script.read_bytes())
    (tmp_path / "CrashAnvil.publish").write_bytes(b"1 1\r\n")
    (tmp_path / "CrashAnvil.exe").write_bytes(b"current exe")
    (tmp_path / "_internal" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal" / "runtime.dll").write_bytes(b"current runtime")
    (tmp_path / "CrashAnvil.exe.previous").write_bytes(b"old exe")
    (tmp_path / "_internal.previous" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal.previous" / "runtime.dll").write_bytes(b"old runtime")
    invalid_path = tmp_path / invalid_backup
    if invalid_backup == "CrashAnvil.exe.previous":
        invalid_path.unlink()
        invalid_path.mkdir()
    else:
        import shutil

        shutil.rmtree(invalid_path)
        invalid_path.write_bytes(b"not a runtime directory")

    result = subprocess.run(
        ["cmd", "/c", str(test_script), "--recover-only"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert (tmp_path / "CrashAnvil.publish").exists()
    assert (tmp_path / "CrashAnvil.exe").read_bytes() == b"current exe"
    assert (tmp_path / "_internal" / "runtime.dll").read_bytes() == b"current runtime"


def test_build_script_keeps_previous_bundle_when_publish_marker_precedes_swap(tmp_path):
    source_script = ROOT / "build_exe.bat"
    test_script = tmp_path / "build_exe.bat"
    test_script.write_bytes(b"@echo on\r\n" + source_script.read_bytes())
    (tmp_path / "CrashAnvil.publish").write_bytes(b"1 1\r\n")
    (tmp_path / "CrashAnvil.exe").write_bytes(b"old exe")
    (tmp_path / "CrashAnvil.exe.previous").write_bytes(b"old exe")
    (tmp_path / "CrashAnvil.exe.new").write_bytes(b"staged exe")
    (tmp_path / "_internal" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal" / "runtime.dll").write_bytes(b"old runtime")
    (tmp_path / "_internal.previous" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal.previous" / "runtime.dll").write_bytes(b"old runtime")
    (tmp_path / "_internal.new" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal.new" / "runtime.dll").write_bytes(b"staged runtime")

    result = subprocess.run(
        ["cmd", "/c", str(test_script), "--recover-only"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "CrashAnvil.exe").read_bytes() == b"old exe"
    assert (tmp_path / "_internal" / "runtime.dll").read_bytes() == b"old runtime"
    assert not (tmp_path / "CrashAnvil.publish").exists()
    assert not (tmp_path / "CrashAnvil.exe.previous").exists()
    assert not (tmp_path / "_internal.previous").exists()


@pytest.mark.parametrize("missing_backup", ["CrashAnvil.exe.previous", "_internal.previous"])
def test_build_script_refuses_to_discard_marker_when_old_bundle_backup_is_missing(tmp_path, missing_backup):
    source_script = ROOT / "build_exe.bat"
    test_script = tmp_path / "build_exe.bat"
    test_script.write_bytes(b"@echo on\r\n" + source_script.read_bytes())
    (tmp_path / "CrashAnvil.publish").write_bytes(b"1 1\r\n")
    (tmp_path / "CrashAnvil.exe").write_bytes(b"new exe")
    (tmp_path / "CrashAnvil.exe.previous").write_bytes(b"old exe")
    (tmp_path / "_internal" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal" / "runtime.dll").write_bytes(b"new runtime")
    (tmp_path / "_internal.previous" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal.previous" / "runtime.dll").write_bytes(b"old runtime")
    missing_path = tmp_path / missing_backup
    if missing_path.is_dir():
        import shutil

        shutil.rmtree(missing_path)
    else:
        missing_path.unlink()

    result = subprocess.run(
        ["cmd", "/c", str(test_script), "--recover-only"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert (tmp_path / "CrashAnvil.publish").exists()
    assert (tmp_path / "CrashAnvil.exe").read_bytes() == b"new exe"
    assert (tmp_path / "_internal" / "runtime.dll").read_bytes() == b"new runtime"
    assert (tmp_path / "CrashAnvil.exe.previous").exists() is (missing_backup != "CrashAnvil.exe.previous")
    assert (tmp_path / "_internal.previous").exists() is (missing_backup != "_internal.previous")


@pytest.mark.parametrize("current_exe_exists", [True, False])
def test_build_script_recovers_previous_executable_and_runtime_after_interrupted_publish(tmp_path, current_exe_exists):
    source_script = ROOT / "build_exe.bat"
    test_script = tmp_path / "build_exe.bat"
    test_script.write_bytes(b"@echo on\r\n" + source_script.read_bytes())
    (tmp_path / "CrashAnvil.publish").write_bytes(b"1 1\r\n")
    if current_exe_exists:
        (tmp_path / "CrashAnvil.exe").write_bytes(b"new exe")
    (tmp_path / "CrashAnvil.exe.previous").write_bytes(b"old exe")
    (tmp_path / "_internal" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal" / "runtime.dll").write_bytes(b"new runtime")
    (tmp_path / "_internal.previous" / "runtime.dll").parent.mkdir()
    (tmp_path / "_internal.previous" / "runtime.dll").write_bytes(b"old runtime")

    result = subprocess.run(
        ["cmd", "/c", str(test_script), "--recover-only"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "CrashAnvil.exe").read_bytes() == b"old exe"
    assert (tmp_path / "_internal" / "runtime.dll").read_bytes() == b"old runtime"
    assert not (tmp_path / "CrashAnvil.exe.previous").exists()
    assert not (tmp_path / "_internal.previous").exists()
    assert not (tmp_path / "CrashAnvil.publish").exists()


def test_pyinstaller_build_script_creates_windowed_onedir_application_at_repo_root():
    script = (ROOT / "build_exe.bat").read_text(encoding="utf-8").lower()
    for option in ("--onedir", "--windowed", "--noconsole", "--name=crashanvil"):
        assert option in script
    assert 'tasklist /fi "imagename eq crashanvil.exe"' in script
    assert 'if exist "_internal.new" rmdir /s /q "_internal.new"\nif exist "_internal.new" exit /b 1' in script
    assert 'if exist "crashanvil.exe.new" del /q "crashanvil.exe.new"\nif exist "crashanvil.exe.new" exit /b 1' in script
    assert "--distpath build\\release" in script
    assert "--specpath build\\spec" in script
    assert '--icon="%~dp0assets\\icon.ico"' in script
    assert '"%~dp0src\\ui;src\\ui"' in script
    assert '"%~dp0assets;assets"' in script
    assert "build\\release\\crashanvil\\crashanvil.exe" in script
    assert "build\\release\\crashanvil\\_internal" in script
    assert '"crashanvil.exe"' in script
    assert '"_internal"' in script
    assert 'robocopy "%~dp0build\\release\\crashanvil\\_internal" "_internal.new" /mir' in script
    assert 'copy /y "build\\release\\crashanvil\\crashanvil.exe" "crashanvil.exe.new"' in script
    assert script.index('copy /y "build\\release\\crashanvil\\crashanvil.exe" "crashanvil.exe.new"') < script.index('echo %had_old_internal% %had_old_exe%>"crashanvil.publish.new"')
    assert 'robocopy "_internal" "_internal.previous" /mir' in script
    assert 'copy /y "crashanvil.exe" "crashanvil.exe.previous"' in script
    assert 'ren "_internal.new" "_internal"' in script
    assert 'robocopy "_internal.previous" "_internal" /mir' in script
    assert 'if exist "crashanvil.publish" exit /b 1' in script
    assert 'set "had_old_internal=0"' in script
    assert 'set "had_old_exe=0"' in script
    assert 'echo %had_old_internal% %had_old_exe%>"crashanvil.publish.new"' in script
    assert 'ren "crashanvil.publish.new" "crashanvil.publish"' in script
    assert 'if not "%had_old_internal%"=="0" if not "%had_old_internal%"=="1" goto recovery_failed' in script
    assert 'if not "%had_old_exe%"=="0" if not "%had_old_exe%"=="1" goto recovery_failed' in script
    assert 'for %%i in (crashanvil.publish) do if not "%%~zi"=="5" goto recovery_failed' in script
    assert '(echo %had_old_internal% %had_old_exe%)>"crashanvil.publish.verify"' in script
    assert 'fc /b "crashanvil.publish" "crashanvil.publish.verify" >nul' in script
    assert 'del /q "crashanvil.publish"' in script
    assert "call :recover_interrupted_publish" in script
    assert ":recover_interrupted_publish" in script
    assert 'if "%had_old_internal%"=="1"' in script
    assert 'if "%had_old_exe%"=="1"' in script
    assert 'rmdir /s /q "_internal"' in script
    assert 'copy /y "crashanvil.exe.previous" "crashanvil.exe"' in script
    assert 'ren "crashanvil.publish.new" "crashanvil.publish"' in script
    assert script.index('copy /y "crashanvil.exe" "crashanvil.exe.previous"') < script.index('ren "crashanvil.publish.new" "crashanvil.publish"')
    assert script.index("call :recover_interrupted_publish") < script.index('"%python%" -m pyinstaller')
    assert ":publish_failed" in script
    assert 'copy /y "crashanvil.exe" "crashanvil.exe.previous"' in script
    assert 'ren "crashanvil.exe.new" "crashanvil.exe"' in script
    assert 'rmdir /s /q "_internal.previous"' in script
    assert "--hidden-import=webview.platforms.winforms" in script
    assert "--collect-all=webview" in script
    assert "--collect-all=pythonnet" in script
    assert "--collect-all=clr_loader" in script
    assert "--collect-all=playwright" in script


def test_readme_documents_install_gui_fallback_reports_and_skill():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    install = re.search(r"```powershell\s*(.*?)```", readme, flags=re.DOTALL)
    assert install, "README must include a Windows installation command block"
    commands = [line.strip() for line in install.group(1).splitlines() if line.strip()]
    assert len(commands) == 3, f"Expected three Windows install commands, got {commands}"
    assert any("pip install -r requirements.txt" in line for line in commands)
    assert any("playwright install chromium" in line for line in commands)
    assert "python main.py" in readme
    assert "start.bat" in readme
    assert "prefers `.venv`" in readme
    assert "crashanvil_cli.py" in readme
    assert "pywebview" in readme
    assert "Playwright's managed Chromium" in readme
    assert "crashanvil.sqlite3" in readme
    assert "%LOCALAPPDATA%\\CrashAnvil" in readme
    assert "%USERPROFILE%\\AppData\\Local\\CrashAnvil" in readme
    assert "points into the executable directory" in readme
    assert "%USERPROFILE%\\AppData\\Local\\CrashAnvilData" in readme
    assert "CrashAnvil.exe" in readme and "_internal/" in readme
    assert "reports/" in readme
    assert "reports/" in readme
    assert "skill/crashanvil/" in readme
    assert "OpenCode" in readme


def test_skill_connection_path_exists():
    assert (ROOT / "skill" / "crashanvil" / "SKILL.md").is_file()


def test_gitignore_excludes_generated_artifacts_and_keeps_fixture_sources():
    ignored = [
        ".venv/Scripts/python.exe",
        "reports/example.json",
        "__pycache__/example.pyc",
        ".pytest_cache/v/cache/nodeids",
        "crashanvil.sqlite3",
        "dist/CrashAnvil/CrashAnvil.exe",
        "CrashAnvil.exe",
        "_internal/Python/python312.dll",
        "webview/Default/Preferences",
        "build/CrashAnvil/main.py",
        "CrashAnvil.spec",
        "_internal.new/Python/python312.dll",
        "_internal.previous/Python/python312.dll",
        "CrashAnvil.exe.new",
        "CrashAnvil.exe.previous",
        "CrashAnvil.publish",
        "CrashAnvil.publish.new",
        "CrashAnvil.publish.verify",
    ]
    for path in ignored:
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", path],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"Expected {path} to be ignored"

    for path in ("reports/.gitkeep", "src/ui/app.js", "tests/fixtures/buggy_target.html"):
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", path],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 1, f"Expected {path} not to be ignored"
