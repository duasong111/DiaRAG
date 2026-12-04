from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "build_hf_space", ROOT / "scripts" / "build_hf_space.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_hf_space_gradio(tmp_path):
    module = _load_module()
    out = module.build(tmp_path / "hf")

    assert (out / "app.py").exists()
    assert (out / "requirements.txt").exists()
    assert (out / "LICENSE").exists()
    assert (out / "src" / "diarag" / "__init__.py").exists()
    assert (out / "index" / "index.html").exists()
    assert (out / "scripts" / "make_sample_export.py").exists()
    assert not (out / "Dockerfile").exists()

    card = (out / "README.md").read_text(encoding="utf-8")
    assert card.startswith("---\n")
    assert "sdk: gradio" in card
    assert "app_file: app.py" in card

    # 主仓库的测试和本地数据不应该被打包进去
    assert not (out / "tests").exists()
    assert not (out / "data").exists()


def test_build_hf_space_docker(tmp_path):
    module = _load_module()
    out = module.build(tmp_path / "hf", sdk="docker")

    assert (out / "Dockerfile").exists()
    assert (out / "docker-entrypoint.sh").exists()
    assert (out / "pyproject.toml").exists()

    card = (out / "README.md").read_text(encoding="utf-8")
    assert "sdk: docker" in card
    assert "app_port: 7860" in card


def test_build_hf_space_static(tmp_path):
    module = _load_module()
    out = module.build(tmp_path / "hf", sdk="static")

    assert (out / "index.html").exists()
    assert (out / "import.html").exists()
    assert (out / "static" / "style.css").exists()
    assert (out / "static" / "common.js").exists()
    assert (out / "static" / "mock-api.js").exists()
    # 静态版不带后端
    assert not (out / "src").exists()
    assert not (out / "app.py").exists()

    index = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="/import.html"' in index
    assert index.index("mock-api.js") < index.index("common.js")

    card = (out / "README.md").read_text(encoding="utf-8")
    assert "sdk: static" in card


def test_build_hf_space_preserves_git(tmp_path):
    module = _load_module()
    out = tmp_path / "hf"
    (out / ".git").mkdir(parents=True)
    (out / ".git" / "marker").write_text("keep", encoding="utf-8")

    module.build(out)

    assert (out / ".git" / "marker").exists()
