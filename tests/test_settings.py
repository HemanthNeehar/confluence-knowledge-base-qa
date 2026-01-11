import pytest
from src.config.settings import settings

def test_settings_initialization():
    """Test that settings can be initialized."""
    assert settings is not None
    assert hasattr(settings, 'atlassian_url')
    assert hasattr(settings, 'atlassian_username')
    assert hasattr(settings, 'atlassian_api_token')

    assert settings.max_documents == 10
    assert settings.app_host == "localhost"
    assert settings.app_port == 8000
