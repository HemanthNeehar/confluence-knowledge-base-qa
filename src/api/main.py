from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
import logging
import asyncio
import json
import os
import sys
import re
import requests
from bs4 import BeautifulSoup
from pathlib import Path
from contextlib import asynccontextmanager

# GitHub Copilot SDK
try:
    from copilot import CopilotClient
    from copilot.generated.session_events import SessionEventType
    COPILOT_SDK_AVAILABLE = True
except ImportError:
    COPILOT_SDK_AVAILABLE = False
    CopilotClient = None
    SessionEventType = None

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from src.config.settings import settings
from src.agent.confluence_retriever import ConfluenceRetriever

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Confluence Knowledge Base QA", version="2.0.0")

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize Confluence retriever
try:
    print('Atlassian URL used: ', settings.atlassian_url)
    confluence_retriever = ConfluenceRetriever(
        url=settings.atlassian_url,
        username=settings.atlassian_username,
        api_token=settings.atlassian_api_token
    )
except Exception as e:
    logger.error(f"Failed to initialize Confluence retriever: {str(e)}")
    confluence_retriever = None

# Initialize Copilot SDK client (singleton, reused across requests)
copilot_client: Optional[Any] = None
copilot_client_lock = asyncio.Lock()

def _find_copilot_cli() -> str:
        """Find the Copilot CLI executable path."""
        possible_paths = [
            Path(os.path.expanduser("~/.local/bin/copilot")),
            Path(os.path.expanduser("~/AppData/Roaming/Code/User/globalStorage/github.copilot-chat/copilotCli/copilot.bat")),
            Path(os.path.expanduser("~/AppData/Roaming/npm/copilot.cmd")),
        ]
        
        for path in possible_paths:
            if path.exists():
                return str(path)
        
        return "copilot"  # Fallback to PATH lookup

async def get_copilot_client():
    """Get or create the Copilot SDK client singleton.
    
    The CopilotClient manages the Copilot CLI process lifecycle automatically
    via JSON-RPC. It handles auth, model management, and session management.
    """
    global copilot_client
    
    if not COPILOT_SDK_AVAILABLE:
        logger.warning("GitHub Copilot SDK not available. Install with: pip install github-copilot-sdk")
        return None
    
    async with copilot_client_lock:
        if copilot_client is None:
            try:
                cli_path = _find_copilot_cli()
                client = CopilotClient({"cli_path": cli_path})

                await client.start()
                copilot_client = client
                logger.info("✅ GitHub Copilot SDK client initialized successfully")
            except FileNotFoundError:
                logger.error("🚫 Copilot CLI not found. The SDK requires the Copilot CLI installed in PATH.")
                logger.error("   Install it: Follow https://docs.github.com/en/copilot/how-tos/set-up/install-copilot-cli")
                return None
            except Exception as e:
                logger.error(f"❌ Failed to initialize Copilot SDK client: {str(e)}")
                return None
        return copilot_client

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: code runs before app starts
    yield
    # Shutdown: code runs after app stops
    global copilot_client
    if copilot_client is not None:
        try:
            await copilot_client.stop()
            logger.info("✅ Copilot SDK client stopped gracefully")
        except Exception as e:
            logger.warning(f"Error stopping Copilot SDK client: {str(e)}")
        finally:
            copilot_client = None

# Pydantic models
class QueryRequest(BaseModel):
    query: str
    action: str = "search"  # search, summarize, follow_up
    space_key: Optional[str] = None  # Filter by specific space
    search_scope: str = "organization"  # "organization" (all org), "user_spaces" (all frequent), or "selected_spaces" (user-selected spaces)

class QueryResponse(BaseModel):
    documents: List[Dict[str, Any]]
    answer: Optional[str] = None
    links: List[Dict[str, str]]

class FollowUpRequest(BaseModel):
    question: str
    context: Optional[str] = None  # Accept context as string

class SingleDocFollowUpRequest(BaseModel):
    question: str
    doc_id: str
    doc_title: str
    doc_url: str
    doc_space: str
    doc_content: str  # Excerpt from search, will fetch full if needed

class SummarizeRequest(BaseModel):
    documents: Optional[List[Dict[str, Any]]] = None  # Optional: specific documents to summarize

# Store context for follow-up questions
conversation_context = {}

# Cache for single document content to prevent repeated fetching
single_doc_content_cache = {}
SINGLE_DOC_CACHE_MAX_SIZE = 50  # Limit cache to prevent memory issues

def clean_response_text(text: str) -> str:
    """Clean response text by removing special characters and formatting issues."""
    if not text:
        return text
    
    # Remove Confluence search highlighting markers
    text = text.replace('@@@hl@@@', '').replace('@@@endhl@@@', '')
    
    # Remove Claude/LLM internal artifacts (XML tags, CDATA, report_intent, etc.)
    # Examples: <script>, <report_intent>, <![CDATA[...]]>, tool calls, etc.
    llm_artifact_patterns = [
        r'<script>.*?</script>',  # Claude XML script tags
        r'<report_intent>.*?</report_intent>',  # Intent reporting tags
        r'</report_intent>',  # Orphaned closing tags
        r'<!\[CDATA\[.*?\]\]>',  # CDATA sections
        r'//\s*\[INTENT:.*?\]',  # Intent comments
        r'//\s*\[TOOL:.*?\]',  # Tool comments
        r'report_intent\(["\'].*?["\']\);?',  # report_intent function calls
        r'edit\(\{.*?\}\);?',  # edit function calls
        r'</summary>',  # Orphaned summary closing tag
        r'<confidence_analysis>.*?</confidence_analysis>',  # Confidence analysis sections
        r'✗\s*Summarizing query.*?Permission denied[^.]*\.?',  # Permission denied messages
        r'\$\s*return\s+["\'].*?["\']\s*Permission denied.*?user',  # Shell-like error messages
    ]
    
    for pattern in llm_artifact_patterns:
        text = re.sub(pattern, '', text, flags=re.DOTALL | re.IGNORECASE)
    
    # Remove GitHub Copilot CLI welcome message
    copilot_welcome_patterns = [
        r'Welcome to GitHub Copilot in the CLI!.*?For more information, see https://gh\.io/gh-copilot-transparency\s*',
        r'I\'m powered by AI.*?share feedback so that we can learn and improve\.\s*',
        r'version \d+\.\d+\.\d+.*?\s*',
        r'Make sure to verify.*?generated code or suggestions,\s*'
    ]
    
    for pattern in copilot_welcome_patterns:
        text = re.sub(pattern, '', text, flags=re.DOTALL | re.IGNORECASE)
    
    # Remove Copilot file reading metadata and PowerShell error messages
    # Examples:
    # "I'll read the file and summarize its content..."
    # "✓ Read ~\AppData\Local\Temp\tmpXXX.txt (6 lines)"
    # "✗ Read the temporary file... $ Get-Content... PowerShell 6+ (pwsh) is not available..."
    copilot_file_metadata_patterns = [
        r'^I\'ll read the file.*?\.[\s\n]*',  # "I'll read the file and summarize..."
        r'^Let me read the file.*?\.[\s\n]*',  # "Let me read the file..."
        r'^\s*✓\s+Read\s+[^\n]+\([^\)]+\)[\s\n]*',  # "✓ Read ~\AppData\...\tmp.txt (6 lines)"
        r'^\s*✓\s+Read\s+.*?\.txt.*?lines?\)[\s\n]*',  # Alternative format
        r'^\s*✗\s+Read.*?PowerShell.*?available.*?[\s\n]+',  # PowerShell error: "✗ Read... PowerShell 6+ is not available"
        r'^\s*✗\s+Read.*?\$\s+Get-Content.*?<exited with error.*?[\s\n]+',  # Full PowerShell error block
        r'^\s*Reading file.*?[\s\n]*',  # "Reading file..."
        r'^\s*File read successfully.*?[\s\n]*',  # "File read successfully"
        r'^I\'ve read the (?:file|content).*?\.[\s\n]*',  # "I've read the file..."
    ]
    
    for pattern in copilot_file_metadata_patterns:
        text = re.sub(pattern, '', text, flags=re.MULTILINE | re.IGNORECASE)
    
    # Remove leading "## Summary:" or similar headers that Copilot adds
    text = re.sub(r'^\s*##\s+Summary:\s*', '', text, flags=re.MULTILINE | re.IGNORECASE)
    
    # Preserve XML formatting by detecting XML-like content and restoring line breaks
    # Look for XML tags and ensure proper formatting
    xml_patterns = [
        # Restore line breaks around XML tags
        (r'(<[^>]+>)\s*(<[^>]+>)', r'\1\n\2'),  # Between XML tags
        (r'(<Option[^>]+/>)\s*(<Option[^>]+/>)', r'\1\n\2'),  # Between Option tags specifically
        (r'(<!--[^>]+-->)\s*(<[^>]+>)', r'\1\n\2'),  # After comments
        (r'(<[^>]+>)\s*(<!--[^>]+-->)', r'\1\n\2'),  # Before comments
    ]
    
    for pattern, replacement in xml_patterns:
        text = re.sub(pattern, replacement, text)
    
    # Clean up markdown formatting from Copilot CLI responses
    markdown_patterns = [
        # Remove "# Explanation:" prefix
        (r'^#\s*Explanation:\s*', ''),
        # Convert markdown headers to clean text
        (r'^###\s*(.+?):\s*', r'\1:\n'),
        (r'^##\s*(.+?):\s*', r'\1:\n'),
        (r'^#\s*(.+?):\s*', r'\1:\n'),
        # Clean up multiple markdown symbols
        (r'#{2,}\s*', ''),
        # Remove bold markdown but keep content
        (r'\*\*(.+?)\*\*', r'\1'),
        # Clean up numbered sections like "#### 1:"
        (r'^####\s*\d+:\s*', ''),
        (r'^###\s*\d+:\s*', ''),
        (r'^##\s*\d+:\s*', ''),
        (r'^#\s*\d+:\s*', ''),
    ]
    
    for pattern, replacement in markdown_patterns:
        text = re.sub(pattern, replacement, text, flags=re.MULTILINE | re.IGNORECASE)
    
    # Remove common encoding issues
    replacements = {
        'â€¢': '•',
        'â€"': '–', 
        'â€™': "'",
        'â€œ': '"',
        'â€': '"',
        'Â': '',
        '\u00a0': ' ',  # Non-breaking space
        '\u2022': '•',  # Bullet point
        '\u2013': '–',  # En dash
        '\u2014': '—',  # Em dash
        '\u2018': "'",  # Left single quotation mark
        '\u2019': "'",  # Right single quotation mark
        '\u201c': '"',  # Left double quotation mark
        '\u201d': '"',  # Right double quotation mark
    }
    
    for old, new in replacements.items():
        text = text.replace(old, new)
    
    # Clean up spacing and line breaks
    text = re.sub(r'\n\s*\n\s*\n+', '\n\n', text)  # Remove excessive line breaks
    text = re.sub(r'[ \t]+', ' ', text)  # Remove extra spaces and tabs
    text = re.sub(r'^\s*•', '•', text, flags=re.MULTILINE)  # Clean bullet spacing
    text = text.strip()
    
    return text

@app.get("/")
async def root():
    """Health check endpoint."""
    return {"message": "Confluence Knowledge Base QA API is running"}

@app.get("/spaces")
async def get_available_spaces(start: int = 0, limit: int = 100, user_focused: bool = True):
    """Get Confluence spaces with pagination for progressive loading.
    
    Args:
        start: Starting index for pagination
        limit: Number of spaces to fetch
        user_focused: If True, prioritize recently accessed spaces for the current user
    """
    if not confluence_retriever:
        raise HTTPException(status_code=500, detail="Confluence retriever not initialized")
    
    try:
        if start == 0 and limit == 100:
            # For backwards compatibility, but now with user focus option
            if user_focused:
                result = confluence_retriever.get_accessible_spaces(batch_size=limit, start=start, user_focused=True)
            else:
                spaces = confluence_retriever.get_all_accessible_spaces_legacy()
                result = {
                    "spaces": spaces, 
                    "has_more": len(spaces) >= limit,
                    "total_fetched": len(spaces),
                    "user_focused": False
                }
            return result
        else:
            # Use new progressive loading method with user focus
            result = confluence_retriever.get_accessible_spaces(
                batch_size=limit, 
                start=start, 
                user_focused=user_focused
            )
            return result
    except Exception as e:
        logger.error(f"Error fetching spaces: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/spaces/batch")
async def get_spaces_batch(start: int = 0, limit: int = 100, user_focused: bool = True):
    """Get a batch of spaces for progressive loading.
    
    Args:
        start: Starting index for pagination
        limit: Number of spaces to fetch
        user_focused: If True, prioritize recently accessed spaces for the current user
    """
    if not confluence_retriever:
        raise HTTPException(status_code=500, detail="Confluence retriever not initialized")
    
    try:
        result = confluence_retriever.get_accessible_spaces(
            batch_size=limit, 
            start=start, 
            user_focused=user_focused
        )
        return result
    except Exception as e:
        logger.error(f"Error fetching spaces batch: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/search", response_model=QueryResponse)
async def search_knowledge_base(request: QueryRequest):
    """Search the Confluence knowledge base for relevant documents.
    
    Args:
        request.search_scope: 
            - "organization": Broad search across all accessible spaces (entire org)
            - "user_spaces": Narrow search across ALL user's frequent spaces from dropdown
            - "selected_spaces": Targeted search across user-selected spaces (1 or more)
    """
    if not confluence_retriever:
        raise HTTPException(status_code=500, detail="Confluence retriever not initialized")
    
    try:
        # Handle search scope
        search_scope = request.search_scope if hasattr(request, 'search_scope') else "organization"
        
        # Handle multiple space keys (comma-separated)
        space_keys = None
        if request.space_key:
            # Check if it's comma-separated (multiple spaces)
            if ',' in request.space_key:
                space_keys = [key.strip() for key in request.space_key.split(',')]
                logger.info(f"Received {len(space_keys)} space keys: {space_keys}")
            else:
                space_keys = [request.space_key]
                logger.info(f"Received single space key: {request.space_key}")
        
        # Handle different search scopes
        if search_scope == "selected_spaces":
            # Selected spaces mode: search in user-selected spaces (1 or more)
            if not space_keys or len(space_keys) < 1:
                raise HTTPException(
                    status_code=400, 
                    detail="selected_spaces mode requires at least one space to be selected"
                )
            logger.info(f"🎯 SELECTED SEARCH: Searching in {len(space_keys)} user-selected space(s): {', '.join(space_keys)}")
            
        elif search_scope == "user_spaces":
            # Narrow mode: search across ALL frequent spaces (not provided, use all from dropdown)
            # Frontend should send ALL frequent space keys when user clicks "Narrow Search"
            if not space_keys:
                logger.warning("user_spaces search requested but no spaces provided - falling back to organization search")
                search_scope = "organization"
            else:
                logger.info(f"🎯 NARROW SEARCH (All Frequent Spaces): Searching in {len(space_keys)} user-frequent space(s)")
                
        else:  # organization
            # Broad mode: search across entire organization
            if space_keys:
                logger.info(f"🌐 BROAD SEARCH: Searching across organization (with {len(space_keys)} space filter)")
            else:
                logger.info(f"🌐 BROAD SEARCH: Searching across entire organization (no filters)")
        
        # OPTIMIZED: Pass space_keys to retriever for single-query multi-space search
        # Uses 'space IN (...)' CQL clause instead of loop (MUCH FASTER)
        documents = confluence_retriever.get_relevant_documents(
            request.query, 
            top_k=settings.max_documents,
            space_key=space_keys[0] if space_keys and len(space_keys) == 1 else None,
            space_keys=space_keys if space_keys and len(space_keys) > 1 else None
        )
        
        if not documents:
            if search_scope == "selected_spaces":
                scope_msg = f"in the selected {len(space_keys)} space(s): {', '.join(space_keys)}"
            elif search_scope == "user_spaces":
                scope_msg = f"in your {len(space_keys)} frequent spaces"
            else:
                scope_msg = "across the organization"
            
            return QueryResponse(
                documents=[],
                links=[],
                answer=f"No relevant documents found for your query {scope_msg}."
            )
        
        # Store documents in context for follow-up questions
        conversation_context['documents'] = documents
        conversation_context['original_query'] = request.query
        conversation_context['search_scope'] = search_scope  # Track search scope
        
        # Create links for frontend display
        links = [
            {
                "title": doc['title'],
                "url": doc['url'],
                "space": doc['space']
            }
            for doc in documents
        ]
        
        return QueryResponse(
            documents=documents,
            links=links,
            answer=None
        )
    
    except Exception as e:
        logger.error(f"Error in search: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

def fetch_full_content(doc_id: str, base_url: str, headers: dict) -> str:
    """Fetch full content for a document on-demand (for summarization).
    
    This is called only when user requests summarization, not during initial search.
    Avoids the 20-40s delay during search by fetching content only when needed.
    """
    try:
        content_url = f"{base_url}/wiki/rest/api/content/{doc_id}"
        content_params = {'expand': 'body.storage'}
        
        response = requests.get(content_url, headers=headers, params=content_params, timeout=10)
        
        if response.status_code == 200:
            content_details = response.json()
            body = content_details.get('body', {}).get('storage', {}).get('value', '')
            
            if body:
                soup = BeautifulSoup(body, 'html.parser')
                full_content = soup.get_text(strip=True)
                # Clean text
                full_content = clean_response_text(full_content)
                logger.info(f"Fetched full content for doc {doc_id}: {len(full_content)} chars")
                return full_content
    except Exception as e:
        logger.warning(f"Could not fetch full content for doc {doc_id}: {str(e)}")
    
    return ""

def ensure_full_content_cached(documents: List[Dict[str, Any]], max_docs: int = 10) -> None:
    """Ensure full content is cached for documents, fetch only if needed.
    
    This function modifies documents in-place, fetching full content only for
    documents that don't already have it. Prevents repeated fetching for the
    same document set across multiple operations (summarize, follow-up, etc.)
    
    Args:
        documents: List of document dictionaries to process
        max_docs: Maximum number of documents to process
    """
    if not documents:
        return
    
    docs_to_process = documents[:max_docs]
    fetch_count = 0
    cache_hit_count = 0
    
    logger.info(f"Ensuring full content for {len(docs_to_process)} documents...")
    
    for i, doc in enumerate(docs_to_process, 1):
        doc_id = doc.get('id')
        doc_content = doc.get('content', '')
        doc_title = doc.get('title', 'Untitled')[:50]
        
        if not doc_id:
            logger.debug(f"Doc {i} '{doc_title}': No ID, skipping content fetch")
            continue
        
        # Check if we need to fetch full content
        needs_full_fetch = (
            len(doc_content) < 1000 or  # Content is short (likely excerpt)
            '@@@hl@@@' in doc_content or  # Has search highlighting markers
            doc_content.strip() == ''  # Empty content
        )
        
        if needs_full_fetch:
            logger.info(f"Doc {i} '{doc_title}': Fetching full content (current: {len(doc_content)} chars)")
            full_content = fetch_full_content(
                doc_id,
                confluence_retriever.base_url,
                confluence_retriever.headers
            )
            if full_content:
                doc['content'] = full_content  # Cache in the document
                fetch_count += 1
                logger.info(f"✅ Doc {i}: Cached {len(full_content)} chars")
            else:
                logger.warning(f"❌ Doc {i}: Could not fetch, keeping excerpt ({len(doc_content)} chars)")
        else:
            # Content already appears to be full
            cache_hit_count += 1
            logger.debug(f"Doc {i} '{doc_title}': Using cached content ({len(doc_content)} chars)")
    
    if fetch_count > 0:
        logger.info(f"📄 Content fetch summary: {fetch_count} fetched, {cache_hit_count} cached")
    else:
        logger.info(f"📄 All {len(docs_to_process)} documents already have full content cached")

def get_cached_single_doc_content(doc_id: str, doc_content: str, doc_title: str) -> str:
    """Get cached content for a single document, fetch if not available or if content is incomplete.
    
    Args:
        doc_id: Document ID for caching
        doc_content: Current document content (might be excerpt)
        doc_title: Document title for logging
        
    Returns:
        Full document content (cached or freshly fetched)
    """
    global single_doc_content_cache
    
    if not doc_id:
        logger.debug(f"No doc ID provided for '{doc_title[:50]}', using provided content")
        return clean_response_text(doc_content)
    
    # Check if content is already full and clean
    needs_full_fetch = (
        len(doc_content) < 1000 or  # Content is short (likely excerpt)
        '@@@hl@@@' in doc_content or  # Has search highlighting markers
        doc_content.strip() == ''  # Empty content
    )
    
    # If content appears complete, check cache for even better version
    if not needs_full_fetch:
        cached_content = single_doc_content_cache.get(doc_id)
        if cached_content and len(cached_content) >= len(doc_content):
            logger.info(f"📄 Single doc cache hit: '{doc_title[:50]}' ({len(cached_content)} chars)")
            return cached_content
        else:
            # Current content is good, cache it for future use
            clean_content = clean_response_text(doc_content)
            _cache_single_doc_content(doc_id, clean_content)
            logger.info(f"📄 Single doc content cached: '{doc_title[:50]}' ({len(clean_content)} chars)")
            return clean_content
    
    # Check cache first for incomplete content
    cached_content = single_doc_content_cache.get(doc_id)
    if cached_content:
        logger.info(f"📄 Single doc cache hit: '{doc_title[:50]}' ({len(cached_content)} chars) - skipping fetch")
        return cached_content
    
    # Need to fetch full content
    logger.info(f"📄 Single doc cache miss: fetching full content for '{doc_title[:50]}' (current: {len(doc_content)} chars)")
    
    full_content = fetch_full_content(
        doc_id,
        confluence_retriever.base_url,
        confluence_retriever.headers
    )
    
    if full_content:
        # Cache the fetched content with size management
        clean_content = clean_response_text(full_content)
        _cache_single_doc_content(doc_id, clean_content)
        logger.info(f"✅ Single doc fetched and cached: '{doc_title[:50]}' ({len(clean_content)} chars)")
        return clean_content
    else:
        # Fallback to provided content, but still cache it
        clean_content = clean_response_text(doc_content)
        _cache_single_doc_content(doc_id, clean_content)
        logger.warning(f"❌ Could not fetch full content for '{doc_title[:50]}', cached excerpt ({len(clean_content)} chars)")
        return clean_content

def _cache_single_doc_content(doc_id: str, content: str) -> None:
    """Cache single document content with size management."""
    global single_doc_content_cache
    
    # Simple LRU: if cache is full, remove oldest entries
    if len(single_doc_content_cache) >= SINGLE_DOC_CACHE_MAX_SIZE:
        # Remove oldest entry (first in dict)
        oldest_key = next(iter(single_doc_content_cache))
        del single_doc_content_cache[oldest_key]
        logger.debug(f"📄 Cache full, removed oldest entry: {oldest_key}")
    
    # Add new entry (or update existing)
    single_doc_content_cache[doc_id] = content

@app.post("/summarize")
async def summarize_documents(request: Optional[SummarizeRequest] = None):
    """Generate a summary using the retrieved documents.
    
    Args:
        request: Optional request with specific documents to summarize.
                 If not provided, uses documents from conversation_context.
    """
    # Use provided documents or fallback to conversation context
    if request and request.documents:
        # Single document or specific documents provided
        documents = request.documents
        logger.info(f"Summarizing {len(documents)} specific document(s) from request")
    elif 'documents' in conversation_context:
        # Use all documents from search context
        documents = conversation_context['documents']
        logger.info(f"Summarizing {len(documents)} document(s) from conversation context")
    else:
        raise HTTPException(status_code=400, detail="No documents found. Please search first or provide documents.")
    
    try:
        original_query = conversation_context.get('original_query', '')
        
        # CACHE FULL CONTENT ON-DEMAND for summarization (with intelligent caching)
        # This happens ONLY when user clicks Summarize, not during search
        # Avoids 20-40s delay during search, but provides full content for summaries
        # OPTIMIZATION: Only fetches content once per document set, caches for subsequent operations
        ensure_full_content_cached(documents, max_docs=10)
        
        original_query = conversation_context.get('original_query', '')
        
        # Prepare context for LLM - PLAIN TEXT, NO NEWLINES (like working terminal command)
        # Remove "Document:" tags and newlines - make it continuous plain text
        context_parts = []
        
        # For single document, use full context (7500 chars), for multiple use limited context
        is_single_doc = len(documents) == 1
        
        if is_single_doc:
            # Single document: use full context
            chars_per_doc = 7500  # Full single document context
            max_docs = 1
            logger.info(f"Single document summarization - using full context ({chars_per_doc} chars)")
        else:
            # Multiple documents: limit to top 5 with reduced chars
            max_docs = min(len(documents), 5)  # Limit to top 5 most relevant documents
            chars_per_doc = 1300  # Reduced to ensure prompt stays under Windows limit
            logger.info(f"Multi-document summarization - using top {max_docs} docs with {chars_per_doc} chars each")
        
        for doc in documents[:max_docs]:
            # Clean content and remove newlines - make it plain text
            clean_content = clean_response_text(doc['content'][:chars_per_doc])
            # Remove newlines and extra spaces
            clean_content = clean_content.replace('\n', ' ').replace('\r', ' ').strip()
            # Just add the content, no "Document:" tag
            context_parts.append(f"{doc['title']}: {clean_content}")
        
        # Join with space, not newlines - continuous plain text
        context = " ".join(context_parts)
        
        # Log context size for debugging
        logger.info(f"Summarizing top {max_docs} documents, total context: {len(context)} chars")
        
        # Use Copilot SDK to generate summary
        # For single document: just summarize without query context
        # For multiple documents: include query for relevance filtering
        if is_single_doc:
            logger.info("Single document: summarizing without query context")
            summary = await generate_llm_response(
                f"Documents: {context}",
                "summarize"
            )
        else:
            logger.info("Multiple documents: summarizing with query context")
            summary = await generate_llm_response(
                f"Query: {original_query}. Documents: {context}",
                "summarize"
            )
        
        # Clean the summary response
        clean_summary = clean_response_text(summary)
        
        return {"summary": clean_summary}
    
    except Exception as e:
        logger.error(f"Error in summarization: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/followup")
async def ask_follow_up_question(request: FollowUpRequest):
    """Answer follow-up questions based on the retrieved documents."""
    try:
        # Track if this is single doc Q&A (for fallback)
        is_single_doc = request.context is not None
        
        # Use provided context or stored context
        if request.context:
            # Single document context provided (from single doc Q&A)
            logger.info("Processing single document Q&A with provided context")
            # Clean the context - remove markers AND newlines for LLM
            context = clean_response_text(request.context)
            context = context.replace('\n', ' ').replace('\r', ' ').strip()
            logger.info(f"Single document context length: {len(context)} chars")
        else:
            # Multi-document follow-up: Use stored documents context (all documents from search)
            documents = conversation_context.get('documents', [])

            if not documents:
                raise HTTPException(status_code=400, detail="No context available. Please search first.")
            
            logger.info(f"Multi-doc follow-up: Retrieved {len(documents)} documents from conversation context")
            
            # CACHE FULL CONTENT ON-DEMAND for follow-up questions (with intelligent caching)
            # OPTIMIZATION: Only fetches content once per document set, reuses for subsequent follow-ups
            ensure_full_content_cached(documents, max_docs=5)  # Top 5 docs for follow-up
            
            # Prepare context for LLM using the now-cached content
            context_parts = []
            for i, doc in enumerate(documents[:5], 1):  # Use top 5 docs with cached content
                # Clean content FIRST (remove markers), then slice, then remove newlines
                clean_content = clean_response_text(doc['content'])[:1500]
                clean_content = clean_content.replace('\n', ' ').replace('\r', ' ').strip()
                # Just add content, no "Document:" tag
                context_parts.append(f"{doc['title']}: {clean_content}")
                logger.debug(f"Document '{doc['title']}': {len(clean_content)} chars in context")
            
            # Join with space, not newlines - continuous plain text
            context = " ".join(context_parts)
            logger.info(f"Multi-doc follow-up: {len(documents[:5])} docs, total context: {len(context)} chars")
        
        # Generate answer using LLM
        # Pass original context only for single doc fallback
        answer = await generate_llm_response(
            f"Question: {request.question}. Context: {context}",
            "follow_up",
            single_doc_context=request.context if is_single_doc else None
        )
        
        # Clean the answer response
        clean_answer = clean_response_text(answer)
        
        # Always add source links from stored documents context
        source_links = []
        documents = conversation_context.get('documents', [])
        if documents:
            source_links = [
                {
                    "title": doc['title'],
                    "url": doc['url'],
                    "space": doc['space']
                }
                for doc in documents[:5]  # Top 5 relevant documents
            ]
        
        return {
            "answer": clean_answer,
            "source_links": source_links
        }
    
    except Exception as e:
        logger.error(f"Error in follow-up question: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/followup_single_doc")
async def ask_follow_up_question_single_doc(request: SingleDocFollowUpRequest):
    """Answer follow-up question for a single document with intelligent content caching."""
    try:
        # Use intelligent caching to get full content (prevents repeated fetching for same doc)
        doc_content = get_cached_single_doc_content(
            request.doc_id,
            request.doc_content,
            request.doc_title
        )
        
        # Prepare context (use full 7500 chars for single doc)
        context = f"Document: {request.doc_title}\n\n{doc_content[:7500]}"
        context = context.replace('\n', ' ').replace('\r', ' ').strip()
        
        # Generate answer using LLM
        # Pass doc info so fallback can create proper links
        doc_info = {
            "title": request.doc_title,
            "url": request.doc_url,
            "space": request.doc_space
        }
        answer = await generate_llm_response(
            f"Question: {request.question}. Context: {context}",
            "follow_up",
            single_doc_context=context,  # For fallback
            single_doc_info=doc_info  # For fallback links
        )
        
        # Clean the answer response
        clean_answer = clean_response_text(answer)
        
        # Return answer with source link to THIS specific document
        source_links = [{
            "title": request.doc_title,
            "url": request.doc_url,
            "space": request.doc_space
        }]
        
        return {
            "answer": clean_answer,
            "source_links": source_links
        }
    
    except Exception as e:
        logger.error(f"Error in single doc follow-up question: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/clear_context")
async def clear_context():
    """Clear the conversation context and single document cache."""
    global conversation_context, single_doc_content_cache
    conversation_context = {}
    single_doc_content_cache = {}
    logger.info("📄 Cleared conversation context and single document cache")
    return {"message": "Context and caches cleared successfully"}

@app.get("/cache_stats")
async def get_cache_stats():
    """Get cache statistics for monitoring."""
    multi_doc_count = len(conversation_context.get('documents', []))
    single_doc_cache_count = len(single_doc_content_cache)
    
    # Calculate total cache size
    single_doc_cache_size = sum(len(content) for content in single_doc_content_cache.values())
    multi_doc_cache_size = sum(len(str(doc.get('content', ''))) for doc in conversation_context.get('documents', []))
    
    return {
        "single_document_cache": {
            "entries": single_doc_cache_count,
            "max_entries": SINGLE_DOC_CACHE_MAX_SIZE,
            "total_size_chars": single_doc_cache_size,
            "usage_percent": round((single_doc_cache_count / SINGLE_DOC_CACHE_MAX_SIZE) * 100, 1)
        },
        "multi_document_context": {
            "documents": multi_doc_count,
            "total_size_chars": multi_doc_cache_size
        },
        "total_cache_size_chars": single_doc_cache_size + multi_doc_cache_size
    }

async def generate_llm_response(prompt: str, task_type: str, single_doc_context: str = None, single_doc_info: Dict[str, str] = None) -> str:
    """Generate response using GitHub Copilot SDK Python client.
    
    Uses the `github-copilot-sdk` library to communicate with Copilot CLI 
    via JSON-RPC (instead of raw subprocess calls). The SDK handles:
    - CLI process lifecycle management
    - Authentication and session management
    - Model routing and response streaming
    - Structured response data (no CLI artifacts to clean)
    
    Args:
        prompt: The prompt to send to LLM
        task_type: Type of task (summarize/follow_up)
        single_doc_context: Optional raw single document context (for fallback)
        single_doc_info: Optional dict with single doc info (title, url, space) for fallback links
    """
    try:
        # Build the full prompt based on task type
        if task_type == "summarize":
            if "Query:" in prompt and "Documents:" in prompt:
                query_part = prompt.split("Query: ")[1].split(". Documents:")[0]
                docs_part = prompt.split("Documents: ", 1)[-1]
                full_prompt = f"DO NOT access any files. DO NOT expand abbreviations or acronyms. SUMMARIZE: {docs_part} FOR QUERY: {query_part}"
            elif "Documents:" in prompt:
                docs_part = prompt.split("Documents: ", 1)[-1]
                full_prompt = f"DO NOT access any files. DO NOT expand abbreviations or acronyms. SUMMARIZE: {docs_part}"
            else:
                full_prompt = f"DO NOT access any files. DO NOT expand abbreviations or acronyms. SUMMARIZE: {prompt}"

        elif task_type == "follow_up":
            if "Question:" in prompt and "Context:" in prompt:
                question_part = prompt.split("Question: ")[1].split(". Context:")[0]
                context_part = prompt.split("Context: ", 1)[-1]
                full_prompt = f"DO NOT access any files. DO NOT expand abbreviations or acronyms. ANSWER QUERY: {question_part} USING CONTEXT: {context_part}"
            else:
                full_prompt = f"DO NOT access any files. DO NOT expand abbreviations or acronyms. ANSWER: {prompt}"
        else:
            full_prompt = prompt
        
        # Clean the full prompt before logging (remove junk markers)
        clean_full_prompt = full_prompt.replace('@@@hl@@@', '').replace('@@@endhl@@@', '')
        
        logger.info(f"Prompt length: {len(clean_full_prompt)} chars")
        logger.info(f"Prompt preview: {clean_full_prompt[:200]}...")
        
        # Get the Copilot SDK client
        client = await get_copilot_client()
        if client is None:
            logger.warning("⚠️ Copilot SDK client not available, using fallback")
            return generate_fallback_response(prompt, task_type, single_doc_context, single_doc_info)
        
        # Tiered model selection strategy for optimal cost and performance
        # Claude Haiku 4.5: Primary model (80% cheaper, fast, great for QA tasks)
        # Claude Sonnet 4.5: First fallback (more capable for complex cases)
        # GPT-5: Secondary fallback (diversity)
        # Claude Sonnet 4: Final fallback (compatibility)
        copilot_models = [
            {"name": "claude-haiku-4.5", "model": "claude-haiku-4.5"},   # Primary: Fast & cheap ⭐
            {"name": "claude-sonnet-4.5", "model": "claude-sonnet-4.5"}, # Fallback: More capable
            {"name": "gpt-5", "model": "gpt-5"},                       # Secondary fallback
            {"name": "claude-sonnet-4", "model": "claude-sonnet-4"}     # Final fallback
        ]
        
        for model_info in copilot_models:
            session = None
            try:
                logger.info(f"Trying {model_info['name']} via Copilot SDK...")
                
                # Create a session with the selected model
                # The SDK communicates with Copilot CLI in server mode via JSON-RPC
                session = await client.create_session({
                    "model": model_info["model"],
                })
                
                # Send prompt and wait for complete response
                # SDK handles streaming/buffering internally with send_and_wait
                response = await asyncio.wait_for(
                    session.send_and_wait({"prompt": clean_full_prompt}),
                    timeout=settings.copilot_timeout
                )
                
                # Extract response content from SDK structured response
                response_text = ""
                if response and hasattr(response, 'data') and hasattr(response.data, 'content'):
                    response_text = response.data.content or ""
                elif response and isinstance(response, dict):
                    response_text = response.get('data', {}).get('content', '')
                
                if response_text and response_text.strip():
                    response_text = response_text.strip()
                    
                    if len(response_text) > 300:
                        logger.info(f'Response from {model_info["name"]}: {response_text[:300]}...')
                    else:
                        logger.info(f'Response from {model_info["name"]}: {response_text}')
                    
                    # Validate response quality
                    unhelpful_indicators = [
                        "explanation not readily available",
                        "suggestion not readily available",
                        "i don't have enough information",
                        "cannot provide",
                        "please revise for better results",
                        "i don't have access",
                        "cannot access",
                        "unable to read",
                        "file not found",
                    ]
                    
                    is_unhelpful = any(indicator in response_text.lower() for indicator in unhelpful_indicators)
                    # SDK responses are cleaner, but still apply light cleaning for encoding issues
                    cleaned_response = clean_response_text(response_text)
                    is_too_short = len(cleaned_response.strip()) < 50
                    
                    if not is_unhelpful and not is_too_short:
                        logger.info(f"✅ Got successful response from {model_info['name']} via Copilot SDK")
                        logger.info(f"Response length: {len(cleaned_response)} characters")
                        return cleaned_response
                    else:
                        logger.warning(f"❌ {model_info['name']} returned unhelpful response: {response_text[:200]}...")
                        continue
                else:
                    logger.warning(f"❌ {model_info['name']} returned empty response")
                    continue
            
            except asyncio.TimeoutError:
                logger.warning(f"⏱️ {model_info['name']} timed out after {settings.copilot_timeout}s")
                # If one model times out, likely all will too (connectivity issue)
                logger.warning("⚡ Timeout detected - skipping remaining models and using fallback")
                break
            except FileNotFoundError:
                logger.warning(f"🚫 Copilot CLI not found for {model_info['name']}")
                logger.warning("⚡ Copilot CLI not found - skipping remaining models")
                break
            except Exception as e:
                logger.warning(f"❌ {model_info['name']} failed: {str(e)}")
                continue
            finally:
                # Clean up the session after each attempt
                if session is not None:
                    try:
                        await session.destroy()
                    except Exception:
                        pass
        
        # All models exhausted - use fallback
        logger.warning("All Copilot SDK models exhausted, using basic document extraction fallback")
        return generate_fallback_response(prompt, task_type, single_doc_context, single_doc_info)
                    
    except Exception as e:
        logger.error(f"Error generating LLM response via Copilot SDK: {str(e)}")
        return generate_fallback_response(prompt, task_type, single_doc_context, single_doc_info)

def generate_fallback_response(prompt: str, task_type: str, single_doc_context: str = None, single_doc_info: Dict[str, str] = None) -> str:
    """Generate a basic fallback response when all LLM methods fail.
    
    Args:
        prompt: The original prompt
        task_type: Type of task (summarize/follow_up)
        single_doc_context: Optional single document context string (for single doc Q&A)
        single_doc_info: Optional dict with single doc info (title, url, space) for proper links
    """
    
    # Determine which documents to use based on context
    if single_doc_context:
        # For single document scenarios, use provided info or extract from context
        documents = []
        if single_doc_info:
            # Use the provided single doc info (includes proper URL)
            documents = [{
                'title': single_doc_info.get('title', 'Document'),
                'content': single_doc_context,
                'url': single_doc_info.get('url', '#'),
                'space': single_doc_info.get('space', 'Unknown')
            }]
        elif single_doc_context.startswith("Document:"):
            try:
                parts = single_doc_context.split("\n\n", 1)
                title = parts[0].replace("Document:", "").strip()
                content = parts[1] if len(parts) > 1 else ""
                documents = [{
                    'title': title,
                    'content': content,
                    'url': '#'  # Fallback if no info provided
                }]
            except Exception:
                documents = []
    elif 'documents' in conversation_context:
        documents = conversation_context['documents']
    else:
        documents = []
    
    # Check if we have documents to work with
    if documents:
        if task_type == "summarize":
            # Create a more comprehensive summary from document titles and content
            summary_parts = [
                "**📋 SUMMARY FROM RETRIEVED DOCUMENTS**",
                "",
                f"Found {len(documents)} relevant documents for your query. Here's what I can extract:",
                ""
            ]
            
            for i, doc in enumerate(documents[:5], 1):  # Use top 5 documents
                title = doc.get('title', 'Untitled Document')
                content = doc.get('content', '')
                
                # Extract key sentences (first few meaningful sentences)
                sentences = [s.strip() for s in content.split('.') if len(s.strip()) > 30]
                key_points = sentences[:3] if sentences else ['Content available in document']
                
                summary_parts.append(f"**{i}. {title}**")
                for point in key_points:
                    if point:
                        summary_parts.append(f"   • {point}")
                summary_parts.append("")
            
            summary_parts.extend([
                "---",
                "⚠️ **Note**: This is a basic extraction due to GitHub Copilot service connectivity issues.",
                "**Troubleshooting**: The issue appears to be with GitHub Copilot service returning 'Explanation not readily available'.",
                "**Solutions**:",
                "• Wait a few minutes and try again (possible rate limiting)",
                "• Check GitHub Copilot subscription status", 
                "• Try refreshing GitHub CLI auth: `gh auth refresh`"
            ])
            
            return "\n".join(summary_parts)
        
        elif task_type == "follow_up":
            # Provide document-based context for follow-up questions with HTML links
            context_info = [
                f"**📚 CONTEXT FROM {len(documents)} DOCUMENTS**",
                "",
                "I found the following relevant documents but cannot provide AI analysis due to GitHub Copilot service issues:",
                ""
            ]
            
            for i, doc in enumerate(documents[:3], 1):
                title = doc.get('title', 'Untitled')
                url = doc.get('url', '#')
                # Use HTML anchor tags instead of markdown links
                context_info.append(f'{i}. <a href="{url}" target="_blank"><strong>{title}</strong></a>')
            
            context_info.extend([
                "",
                "**Please check these documents directly for detailed information.**",
                "",
                "⚠️ **GitHub Copilot Issue**: Service returning 'Explanation not readily available'",
                "Try again in a few minutes."
            ])
            
            return "\n".join(context_info)
    
    # Generic fallback responses with troubleshooting info
    fallback_responses = {
        "summarize": """**⚠️ LLM Service Unavailable**

GitHub Copilot service is currently returning "Explanation not readily available" responses.

**Possible causes:**
• Rate limiting from GitHub Copilot service
• Temporary service connectivity issues  
• Authentication problems

**Try these solutions:**
1. Wait 5-10 minutes and try again
2. Refresh GitHub auth: `gh auth refresh`
3. Check Copilot subscription status""",

        "follow_up": """**⚠️ Unable to process follow-up question**

GitHub Copilot service connectivity issue detected.

**Please try:**
1. Waiting a few minutes (possible rate limiting)
2. Refreshing authentication: `gh auth refresh`""",

        "search": "GitHub Copilot service issue detected. Please check authentication and try again."
    }
    
    return fallback_responses.get(task_type, "LLM service temporarily unavailable due to GitHub Copilot connectivity issues.")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.app_host, port=settings.app_port)