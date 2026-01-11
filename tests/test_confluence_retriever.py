import pytest
from unittest.mock import Mock, patch
from src.agent.confluence_retriever import ConfluenceRetriever

@pytest.fixture
def mock_confluence_retriever():
    """Create a mock ConfluenceRetriever for testing."""
    with patch('src.agent.confluence_retriever.Confluence'), \
         patch('src.agent.confluence_retriever.SentenceTransformer'), \
         patch('src.agent.confluence_retriever.RecursiveCharacterTextSplitter'):
        
        retriever = ConfluenceRetriever(
            url="https://test.atlassian.net",
            username="test@example.com",
            api_token="test-token"
        )
        return retriever

def test_confluence_retriever_initialization(mock_confluence_retriever):
    """Test ConfluenceRetriever initialization."""
    assert mock_confluence_retriever is not None
    assert hasattr(mock_confluence_retriever, 'confluence')
    assert hasattr(mock_confluence_retriever, 'embeddings')
    assert hasattr(mock_confluence_retriever, 'text_splitter')

def test_search_confluence_empty_query(mock_confluence_retriever):
    """Test search with empty results."""
    with patch.object(mock_confluence_retriever.confluence, 'cql', return_value={'results': []}):
        results = mock_confluence_retriever.search_confluence("test query")
        assert results == []
