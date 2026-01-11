import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, Mock
from src.api.main import app

client = TestClient(app)

def test_root_endpoint():
    """Test the root health check endpoint."""
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {"message": "Confluence Knowledge Base QA API is running"}

def test_search_endpoint_no_retriever():
    """Test search endpoint when retriever is not initialized."""
    with patch('src.api.main.confluence_retriever', None):
        response = client.post("/search", json={"query": "test query"})
        assert response.status_code == 500
        assert "Confluence retriever not initialized" in response.json()["detail"]

@patch('src.api.main.confluence_retriever')
def test_search_endpoint_success(mock_retriever):
    """Test successful search endpoint."""
    mock_documents = [
        {
            'title': 'Test Document',
            'content': 'Test content',
            'url': 'https://test.atlassian.net/wiki/test',
            'space': 'Test Space',
            'id': 'test-id'
        }
    ]
    mock_retriever.get_relevant_documents.return_value = mock_documents
    
    response = client.post("/search", json={"query": "test query"})
    assert response.status_code == 200
    data = response.json()
    assert len(data["documents"]) == 1
    assert len(data["links"]) == 1
    assert data["links"][0]["title"] == "Test Document"

@patch('subprocess.run')
def test_generate_llm_response_copilot_success(mock_subprocess):
    """Test LLM response generation using Copilot CLI."""
    from src.api.main import generate_llm_response
    import asyncio
    
    # Mock successful Copilot CLI response with longer content to pass unhelpful detection
    mock_result = Mock()
    mock_result.returncode = 0
    mock_result.stdout = "This is a comprehensive test summary from Copilot CLI that provides detailed analysis of the documents and covers all the key points mentioned in the query. The response is long enough to pass the unhelpful detection logic."
    mock_result.stderr = ""
    mock_subprocess.return_value = mock_result
    
    # Test the function
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    
    result = loop.run_until_complete(generate_llm_response("Test prompt", "summarize"))
    
    assert "comprehensive test summary" in result
    assert mock_subprocess.called

def test_clear_context_endpoint():
    """Test clear context endpoint."""
    response = client.post("/clear_context")
    assert response.status_code == 200
    assert response.json() == {"message": "Context cleared successfully"}
