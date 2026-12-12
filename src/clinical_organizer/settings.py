import base64
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    api_token: str = field(repr=False)
    encryption_key: bytes = field(repr=False)
    mode: Literal["mock", "restricted"]
    dps_xsd: Path | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        dsn = os.environ.get("DATABASE_URL", "")
        token = os.environ.get("NFSE_API_TOKEN", "")
        if not dsn or len(token) < 32:
            raise ValueError("Set DATABASE_URL and an NFSE_API_TOKEN of at least 32 characters.")
        try:
            key = base64.b64decode(
                os.environ.get("NFSE_ENCRYPTION_KEY", ""), altchars=b"-_", validate=True
            )
        except ValueError:
            raise ValueError("NFSE_ENCRYPTION_KEY must be a base64-encoded 32-byte key.") from None
        if len(key) != 32:
            raise ValueError("NFSE_ENCRYPTION_KEY must be a base64-encoded 32-byte key.")

        mode = os.environ.get("NFSE_MODE", "mock")
        if mode not in ("mock", "restricted"):
            raise ValueError("NFSE_MODE must be mock or restricted.")
        xsd = os.environ.get("NFSE_DPS_XSD")
        if mode == "restricted" and (not xsd or not Path(xsd).is_file()):
            raise ValueError("Restricted mode requires NFSE_DPS_XSD from the official XSD bundle.")
        return cls(dsn, token, key, mode, Path(xsd) if xsd else None)
