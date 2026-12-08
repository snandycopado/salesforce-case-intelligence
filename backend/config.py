from pydantic import field_validator
from pydantic_settings import BaseSettings
from pathlib import Path


class Settings(BaseSettings):
    sf_username: str = ""
    sf_password: str = ""
    sf_security_token: str = ""
    sf_domain: str = "login"
    # Tried if login via sf_domain fails (e.g. org's My Domain, without .salesforce.com).
    sf_fallback_domain: str = "trainningdemo-dev-ed.my"
    # OAuth client credentials (Connected App / External Client App). When set,
    # these are used instead of username + password + token (SOAP login).
    sf_consumer_key: str = ""
    sf_consumer_secret: str = ""

    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-6"

    @field_validator("sf_username", "sf_password", "sf_security_token", "sf_domain",
                     "sf_consumer_key", "sf_consumer_secret", "anthropic_api_key", mode="before")
    @classmethod
    def _strip(cls, v):
        # Tolerate values pasted with surrounding whitespace or quotes.
        if isinstance(v, str):
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1].strip()
        return v

    @field_validator("sf_domain")
    @classmethod
    def _normalize_domain(cls, v: str) -> str:
        # Accept "https://x.my.salesforce.com/" as well as "x.my".
        v = v.removeprefix("https://").rstrip("/")
        return v.removesuffix(".salesforce.com") or "login"

    knowledge_base_dir: Path = Path("./knowledge_base/articles")
    vector_store_dir: Path = Path("./knowledge_base/vectors")
    company_knowledge_dir: Path = Path("./company_knowledge")

    voyage_api_key: str = ""
    vector_search_top_k: int = 5
    confidence_threshold: float = 0.75

    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
