"""0단계 확인: 노트북에 필요한 패키지가 깔렸는지 봅니다. 모델이나 API는 부르지 않습니다."""

import importlib
import sys

import pytest

PACKAGES = [
    "langchain",
    "langgraph",
    "langchain_anthropic",
    "langchain_ollama",
    "transformers",
    "torch",
    "sklearn",
    "pydantic",
    "tldextract",
    "dotenv",
    "streamlit",
    "rapidfuzz",
]


def test_python_version():
    assert sys.version_info[:2] == (3, 11)


@pytest.mark.parametrize("name", PACKAGES)
def test_import(name):
    importlib.import_module(name)
