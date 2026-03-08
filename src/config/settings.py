import os
from typing import Optional
from pydantic import BaseModel
from dotenv import load_dotenv
import sys
import struct
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

class Settings(BaseModel):
    # Atlassian Configuration
    load_dotenv(dotenv_path=".env")
    atlassian_url: str = os.getenv("ATLASSIAN_URL", "")
    atlassian_username: str = os.getenv("ATLASSIAN_USERNAME", "")
    atlassian_api_token: str = os.getenv("ATLASSIAN_API_TOKEN", "")
    
    # GitHub Copilot SDK Configuration
    # Supports both USE_COPILOT_SDK (new) and USE_COPILOT_CLI (legacy) env vars
    use_copilot_sdk: bool = os.getenv("USE_COPILOT_SDK", os.getenv("USE_COPILOT_CLI", "true")).lower() == "true"
    copilot_timeout: int = int(os.getenv("COPILOT_TIMEOUT", "30"))
    
    # Python Architecture Detection (32-bit vs 64-bit)
    # Detects if running on 32-bit Python (affects library compatibility)
    is_32_bit_python: bool = struct.calcsize("P") * 8 == 32
    
    # Application Configuration
    max_documents: int = 10
    app_host: str = "localhost"
    app_port: int = 8000
    debug: bool = False
    
    # Context length chosen for Single document Summary/ Question answer sections
    single_doc_context_limit: int = 7500
    
    class Config:
        env_file = ".env"

settings = Settings()
