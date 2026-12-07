"""Runtime settings. Every value can be overridden with a FABRIC7_* environment variable."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FABRIC7_", env_file=".env", extra="ignore")

    # Data locations. The graph is an embedded Relate store: a directory on disk, no server.
    data_dir: Path = REPO_ROOT / "data"
    store_dir: Path | None = None  # default: data/store/fabric7
    scratch_dir: Path | None = None  # sandboxes for the planet scan and the proof; default: data/store/scratch
    frontend_data_dir: Path = REPO_ROOT / "frontend" / "public" / "data"

    # Physics: light in silica, n = 1.4682 -> tau = n / c
    refractive_index: float = 1.4682
    speed_of_light_km_s: float = 299_792.458

    # Layer 7 workload constants (MLSys-modeled)
    stall_loss_usd_per_hour: float = 18_420.00
    max_jitter_ms: float = 12.0
    # Modelled counterfactual for the impact readout: BGP/IGP reconvergence plus manual traffic
    # engineering after a subsea cut. An assumption, labelled as such in the UI.
    legacy_reconvergence_s: float = 180.0
    auto_proof: bool = True  # after each fix, check that cut's answers against SQLite

    # Routing
    max_hops: int = 12
    candidate_paths: int = 3

    # Language model for the LLM agent and Ask the graph (the Playbook agent needs none).
    #   "gemini"    Google Gemini with GEMINI_API_KEY (or Vertex AI when FABRIC7_VERTEX_PROJECT_ID is set)
    #   "anthropic" Claude with ANTHROPIC_API_KEY
    #   "vertex"    Claude on Vertex AI with Application Default Credentials
    # Left empty, the provider is picked from whichever key is present.
    llm_provider: str = ""
    anthropic_model: str = "claude-opus-5-5"
    gemini_model: str = "gemini-2.5-flash"  # stable and fast; the 3.x previews were overloaded in Dec 2026
    gemini_api_key: str | None = Field(default=None, validation_alias=AliasChoices("GEMINI_API_KEY",
                                       "GOOGLE_API_KEY", "FABRIC7_GEMINI_API_KEY"))
    anthropic_api_key: str | None = Field(default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY",
                                          "FABRIC7_ANTHROPIC_API_KEY"))
    vertex_project_id: str | None = None
    vertex_region: str = "global"
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    # A public demo turns Gemini off (FABRIC7_LLM_ENABLED=false) so visitors cannot spend the model budget;
    # the Playbook agent, cuts, the planet scan and the proof need no model.
    llm_enabled: bool = True
    # A public demo returns to the start screen when an incident is left alone this long (0 = never).
    idle_reset_minutes: float = 0
    # Hourly caps on Gemini for a public demo, for the whole site and per visitor (0 = no limit).
    # Over the agent cap, a fix runs the Playbook instead; over the Ask cap, Ask says to try later.
    agent_hourly_limit: int = 0
    agent_visitor_hourly_limit: int = 0
    ask_hourly_limit: int = 0
    ask_visitor_hourly_limit: int = 0
    # Public demo: never leave a visitor waiting on a busy model. Gemini gets one quick retry on a rate limit
    # and 25 s per answer, and if it fails or stops early, the Playbook finishes the fix on the live graph.
    llm_fail_fast: bool = False

    @property
    def provider(self) -> str:
        """The model provider in use: the configured one, else whichever credential is present."""
        if self.llm_provider:
            return self.llm_provider
        if self.anthropic_api_key:
            return "anthropic"
        return "gemini"

    @property
    def llm_available(self) -> bool:
        """Whether the LLM agent and Ask the graph can run here."""
        if not self.llm_enabled:
            return False
        if self.provider == "gemini":
            return bool(self.gemini_api_key or self.vertex_project_id)
        if self.provider == "anthropic":
            return bool(self.anthropic_api_key)
        return bool(self.vertex_project_id)

    @property
    def model_name(self) -> str:
        return self.gemini_model if self.provider == "gemini" else self.anthropic_model

    @property
    def tau_ms_per_km(self) -> float:
        """Propagation delay in milliseconds per kilometre (~0.004897)."""
        return self.refractive_index / self.speed_of_light_km_s * 1000.0

    @property
    def stall_loss_usd_per_second(self) -> float:
        return self.stall_loss_usd_per_hour / 3600.0

    @property
    def store_path(self) -> Path:
        return self.store_dir or self.data_dir / "store" / "fabric7"

    @property
    def scratch_path(self) -> Path:
        return self.scratch_dir or self.data_dir / "store" / "scratch"

    @property
    def snapshot_path(self) -> Path:
        """A clean, committed Relate store: copied into place on first start instead of building one."""
        return self.data_dir / "snapshot" / "fabric7"

    @property
    def graph_dir(self) -> Path:
        return self.data_dir / "graph"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"


@lru_cache
def get_settings() -> Settings:
    return Settings()
