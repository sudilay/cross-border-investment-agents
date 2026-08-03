import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv()

# src/projects/p208/
BASE_DIR = Path(__file__).parent.parent


@dataclass
class Settings:
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "openai"))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "gpt-4o-mini"))
    llm_api_key: str = field(
        default_factory=lambda: os.getenv("LLM_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or os.getenv("ANTHROPIC_API_KEY")
        or ""
    )
    embed_model: str = field(default_factory=lambda: os.getenv("EMBED_MODEL", "text-embedding-3-small"))
    chroma_path: str = field(
        default_factory=lambda: os.getenv("CHROMA_PATH", str(BASE_DIR / "data" / "chroma"))
    )
    kbs_path: str = field(
        default_factory=lambda: os.getenv("KBS_PATH", str(BASE_DIR / "data" / "kbs"))
    )
    temperature_manager: float = 0.1
    temperature_specialist: float = 0.1
    temperature_guardrail: float = 0.0
    temperature_decision: float = 0.0
    max_retrieval_rounds: int = 4
    retrieval_k: int = 5
    allowed_jurisdictions: tuple = (
        "DE", "EU", "TR", "US", "NL", "IT", "ES", "FR", "AT", "CH", "BE", "DK", "PL",
    )


settings = Settings()


class GraphConfig(BaseModel):
    """Runtime configuration for graph topology and feature toggles."""
    enable_input_guardrail: bool = True
    enable_output_guardrail: bool = True
    enable_memory: bool = True
    enable_agentic_kb_routing: bool = True
    topology: Literal["hub_spoke", "swarm", "single_agent"] = "hub_spoke"
    simple_rag: bool = False          # for single-agent RAG exps (exps 2-3)
    legal_always_all_kbs: bool = False  # for exp 8
    input_llm_classifier_enabled: bool = False  # optional LLM injection classifier
    inject_condensed_context: bool = False  # fair-baseline: static KB summary injected into single-agent prompt
    enable_supersede: bool = True          # whether memory supersede/forget runs after synthesis
    exp_id: str = "exp5_full_stack"

    @classmethod
    def from_yaml(cls, path: str | Path) -> "GraphConfig":
        import yaml
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        return cls(**raw)


def get_llm(temperature: float | None = None, model: str | None = None):
    """Factory that returns a LangChain chat model based on settings."""
    from langchain_core.language_models import BaseChatModel

    temp = temperature if temperature is not None else settings.temperature_specialist
    m = model or settings.llm_model

    if settings.llm_provider == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=m,
            temperature=temp,
            api_key=settings.llm_api_key or None,
        )
    elif settings.llm_provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(
            model=m,
            temperature=temp,
            api_key=settings.llm_api_key or None,
        )
    else:
        raise ValueError(f"Unknown LLM_PROVIDER: {settings.llm_provider!r}. Use 'openai' or 'anthropic'.")


def get_embeddings():
    """Factory for embedding model."""
    from langchain_openai import OpenAIEmbeddings
    return OpenAIEmbeddings(
        model=settings.embed_model,
        api_key=settings.llm_api_key or None,
    )
