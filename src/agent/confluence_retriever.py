import os
import logging
from typing import List, Dict, Any
import requests
from bs4 import BeautifulSoup
from langchain_text_splitters import RecursiveCharacterTextSplitter
import base64
import re
import math
import sys

# Conditional imports for sentence transformers with robust error handling
try:
    from sentence_transformers import SentenceTransformer
    SENTENCE_TRANSFORMERS_AVAILABLE = True
except ImportError:
    SENTENCE_TRANSFORMERS_AVAILABLE = False
    SentenceTransformer = None

logger = logging.getLogger(__name__)

def cosine_similarity_manual(vec1: List[float], vec2: List[float]) -> float:
    """
    Calculate cosine similarity between two vectors manually (without sklearn).
    Compatible with both 32-bit and 64-bit Python.
    
    Args:
        vec1: First vector
        vec2: Second vector
    
    Returns:
        Cosine similarity score between 0 and 1
    """
    if len(vec1) != len(vec2):
        raise ValueError("Vectors must have the same length")
    
    # Calculate dot product
    dot_product = sum(a * b for a, b in zip(vec1, vec2))
    
    # Calculate magnitudes
    magnitude1 = math.sqrt(sum(a * a for a in vec1))
    magnitude2 = math.sqrt(sum(b * b for b in vec2))
    
    # Avoid division by zero
    if magnitude1 == 0 or magnitude2 == 0:
        return 0.0
    
    # Calculate cosine similarity
    similarity = dot_product / (magnitude1 * magnitude2)
    
    # Clamp to [0, 1] range
    return max(0.0, min(1.0, similarity))

class ConfluenceRetriever:
    def __init__(self, url: str, username: str, api_token: str):
        """Initialize Confluence retriever with API credentials."""
        # Remove trailing slash and /wiki suffix since we add it in API calls
        if url.endswith('/wiki/'):
            self.base_url = url[:-len('/wiki/')]
        elif url.endswith('/wiki'):
            self.base_url = url[:-len('/wiki')]
        else:
            self.base_url = url.rstrip('/')

        self.username = username
        self.api_token = api_token
        
        # Create authentication header
        auth_string = f"{username}:{api_token}"
        auth_bytes = auth_string.encode('ascii')
        auth_b64 = base64.b64encode(auth_bytes).decode('ascii')
        
        self.headers = {
            'Authorization': f'Basic {auth_b64}',
            'Accept': 'application/json',
            'Content-Type': 'application/json'
        }
        
        # Initialize embeddings with comprehensive error handling
        self.embeddings = None
        if SENTENCE_TRANSFORMERS_AVAILABLE:
            success = self._initialize_embeddings()
            if success:
                logger.info("✅ Sentence transformers loaded - Hybrid scoring enabled")
            else:
                logger.warning("⚠️ Sentence transformers failed to initialize - Using native Confluence ranking only")
        else:
            logger.info("⚠️ Sentence transformers not available - Using native Confluence ranking only")

        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,
            chunk_overlap=200
        )
    
    def _initialize_embeddings(self) -> bool:
        """Initialize sentence transformers with multiple fallback models.
        
        Returns:
            bool: True if any model loaded successfully, False otherwise
        """
        # List of models to try in order of preference
        # Start with lightweight, fast models, then more capable ones
        fallback_models = [
            'all-MiniLM-L6-v2',      # Original model (384 dim, fast, good quality)
            'all-MiniLM-L12-v2'      # Better quality, still fast (384 dim)
        ]
        
        for model_name in fallback_models:
            try:
                logger.info(f"Attempting to load sentence transformer model: {model_name}")
                self.embeddings = SentenceTransformer(model_name)
                
                # Test the model with a simple encoding to ensure it works
                test_text = "test sentence for model validation"
                test_embedding = self.embeddings.encode([test_text])
                
                if test_embedding is not None and len(test_embedding) > 0:
                    logger.info(f"✅ Successfully loaded model: {model_name} (dim: {len(test_embedding[0])})")
                    return True
                else:
                    logger.warning(f"❌ Model {model_name} loaded but failed validation test")
                    continue
                    
            except Exception as e:
                logger.warning(f"❌ Failed to load {model_name}: {str(e)}")
                
                # Check if it's a network/download issue
                if any(term in str(e).lower() for term in ['403', 'forbidden', 'connection', 'network', 'timeout', 'http']):
                    logger.warning(f"   └─ Network/download issue detected for {model_name}")
                else:
                    logger.warning(f"   └─ Other error: {str(e)[:100]}...")
                continue
        
        # All models failed
        logger.error("❌ All sentence transformer models failed to load")
        logger.info("💡 Suggestions:")
        logger.info("   • Check internet connection and firewall settings")
        logger.info("   • Try: pip install --upgrade sentence-transformers")
        logger.info("   • Try: pip install --upgrade torch transformers")
        logger.info("   • Check HuggingFace Hub status: https://status.huggingface.co/")
        logger.info("   • Application will continue with Confluence native ranking only")
        
        self.embeddings = None
        return False
    
    def get_accessible_spaces(self, batch_size: int = 100, start: int = 0, user_focused: bool = True) -> Dict[str, Any]:
        """Get accessible spaces with pagination support for progressive loading.
        
        Args:
            batch_size: Number of spaces to fetch in this batch
            start: Starting index for pagination
            user_focused: If True, prioritize recently accessed spaces for the current user
        """
        try:
            logger.info(f"Fetching spaces batch: start={start}, limit={batch_size}, user_focused={user_focused}")
            
            if user_focused and start == 0:
                # First, try to get user-specific recently accessed spaces
                user_spaces = self._get_user_recently_accessed_spaces(limit=200)
                if user_spaces:
                    logger.info(f"Found {len(user_spaces)} user-focused spaces")
                    return {
                        "spaces": user_spaces[:batch_size],
                        "has_more": len(user_spaces) > batch_size,
                        "total_fetched": len(user_spaces),
                        "user_focused": True
                    }
                else:
                    logger.info("User-focused space discovery returned no results, falling back to standard fetch")
            
            # Fallback to standard space fetching
            spaces_url = f"{self.base_url}/wiki/rest/api/space"
            params = {
                'limit': batch_size,
                'start': start,
                'expand': 'description.plain'
            }
            
            response = requests.get(spaces_url, headers=self.headers, params=params, timeout=50)
            
            if response.status_code != 200:
                logger.error(f"Failed to fetch spaces: HTTP {response.status_code}")
                if response.status_code == 401:
                    logger.error("Authentication failed - check your credentials")
                return {"spaces": [], "has_more": False, "total_fetched": 0}
            
            spaces_data = response.json()
            results = spaces_data.get('results', [])
            
            batch_spaces = []
            for space in results:
                space_key = space.get('key', '')
                space_name = space.get('name', space_key)
                space_type = space.get('type', 'global')
                
                if space_key:  # Only add spaces with valid keys
                    batch_spaces.append({
                        'key': space_key,
                        'name': space_name,
                        'type': space_type
                    })
            
            # Check if there are more results
            has_more = len(results) >= batch_size
            
            logger.info(f"Fetched {len(batch_spaces)} spaces in this batch (has_more: {has_more})")
            
            return {
                "spaces": batch_spaces,
                "has_more": has_more,
                "total_fetched": len(batch_spaces),
                "user_focused": False
            }
                
        except Exception as e:
            logger.error(f"Error fetching spaces batch: {str(e)}")
            return {"spaces": [], "has_more": False, "total_fetched": 0}

    def _get_user_recently_accessed_spaces(self, limit: int = 200) -> List[Dict[str, str]]:
        """Get spaces where the current user has contributed, watched, or has recent activity.
        
        Uses Confluence CQL queries to get truly user-specific spaces:
        1. Spaces where user has contributed (created/modified content)
        2. Spaces where user is watching content
        3. Recently active spaces in user's organization (fallback)
        """
        try:
            user_spaces = {}  # Keyed by space_key to avoid duplicates
            
            # Strategy 1: Get spaces where user is a contributor (MOST RELEVANT)
            logger.info("Fetching spaces where user has contributed...")
            try:
                search_url = f"{self.base_url}/wiki/rest/api/search"
                params = {
                    'cql': 'contributor = currentUser() order by lastmodified desc',
                    'limit': 50,
                    'expand': 'content.space,content.version'
                }
                
                response = requests.get(search_url, headers=self.headers, params=params, timeout=30)
                
                if response.status_code == 200:
                    results = response.json().get('results', [])
                    logger.info(f"Found {len(results)} items where user is contributor")
                    
                    for item in results:
                        try:
                            content = item.get('content', {})
                            space_info = content.get('space', {})
                            space_key = space_info.get('key')
                            
                            if not space_key:
                                continue
                            
                            if space_key in user_spaces:
                                # Increment score for multiple contributions
                                user_spaces[space_key]['user_activity_score'] += 5
                            else:
                                user_spaces[space_key] = {
                                    'key': space_key,
                                    'name': space_info.get('name', space_key),
                                    'type': space_info.get('type', 'global'),
                                    'last_activity': content.get('version', {}).get('when', ''),
                                    'user_activity_score': 20  # High score for user contributions
                                }
                        except Exception as e:
                            logger.debug(f"Error processing contributor result: {str(e)}")
                            continue
                else:
                    logger.warning(f"Contributor search failed: HTTP {response.status_code}")
            except Exception as e:
                logger.warning(f"Could not fetch contributor spaces: {str(e)}")
            
            # Strategy 2: Get spaces where user is watching content (ALSO VERY RELEVANT)
            logger.info("Fetching spaces where user is watching content...")
            try:
                params = {
                    'cql': 'watcher = currentUser()',
                    'limit': 30,
                    'expand': 'content.space,content.version'
                }
                
                response = requests.get(search_url, headers=self.headers, params=params, timeout=30)
                
                if response.status_code == 200:
                    results = response.json().get('results', [])
                    logger.info(f"Found {len(results)} watched items")
                    
                    for item in results:
                        try:
                            content = item.get('content', {})
                            space_info = content.get('space', {})
                            space_key = space_info.get('key')
                            
                            if not space_key:
                                continue
                            
                            if space_key in user_spaces:
                                # Boost score for watched spaces
                                user_spaces[space_key]['user_activity_score'] += 3
                            else:
                                user_spaces[space_key] = {
                                    'key': space_key,
                                    'name': space_info.get('name', space_key),
                                    'type': space_info.get('type', 'global'),
                                    'last_activity': content.get('version', {}).get('when', ''),
                                    'user_activity_score': 15  # High score for watched spaces
                                }
                        except Exception as e:
                            logger.debug(f"Error processing watcher result: {str(e)}")
                            continue
                else:
                    logger.warning(f"Watcher search failed: HTTP {response.status_code}")
            except Exception as e:
                logger.warning(f"Could not fetch watched spaces: {str(e)}")
            
            logger.info(f"Found {len(user_spaces)} user-specific spaces so far")
            
            # Strategy 3: If we have very few user-specific spaces, get recent organizational spaces
            if len(user_spaces) < 10:
                logger.info(f"Only {len(user_spaces)} user-specific spaces, fetching organizational spaces...")
                try:
                    # Get recently modified content that user can access
                    params = {
                        'cql': 'type = page order by lastmodified desc',
                        'limit': 50,
                        'expand': 'content.space,content.version'
                    }
                    
                    response = requests.get(search_url, headers=self.headers, params=params, timeout=30)
                    
                    if response.status_code == 200:
                        results = response.json().get('results', [])
                        logger.info(f"Found {len(results)} recent organizational pages")
                        
                        for item in results:
                            try:
                                content = item.get('content', {})
                                space_info = content.get('space', {})
                                space_key = space_info.get('key')
                                
                                if not space_key or space_key in user_spaces:
                                    continue
                                
                                user_spaces[space_key] = {
                                    'key': space_key,
                                    'name': space_info.get('name', space_key),
                                    'type': space_info.get('type', 'global'),
                                    'last_activity': content.get('version', {}).get('when', ''),
                                    'user_activity_score': 5  # Lower score for organizational spaces
                                }
                            except Exception as e:
                                logger.debug(f"Error processing organizational result: {str(e)}")
                                continue
                    else:
                        logger.warning(f"Organizational search failed: HTTP {response.status_code}")
                except Exception as e:
                    logger.warning(f"Could not fetch organizational spaces: {str(e)}")
            
            logger.info(f"Total unique spaces found: {len(user_spaces)}")
            
            # If still very few, use standard space list as final fallback
            if len(user_spaces) < 5:
                logger.warning(f"Very few user spaces ({len(user_spaces)}), using standard space list...")
                return self._get_standard_spaces_fast(limit)
            
            # Convert to list and sort by user activity score
            result_spaces = list(user_spaces.values())
            result_spaces.sort(key=lambda x: (
                x.get('user_activity_score', 0),  # Primary: User activity score
                x.get('last_activity', ''),       # Secondary: Recent activity
                x.get('name', '').lower()         # Tertiary: Alphabetical
            ), reverse=True)
            
            logger.info(f"Returning {len(result_spaces[:limit])} user-focused spaces")
            return result_spaces[:limit]
            
        except Exception as e:
            logger.error(f"Error getting user recently accessed spaces: {str(e)}")
            # Final fallback: get standard spaces quickly
            return self._get_standard_spaces_fast(limit)


    def _get_standard_spaces_fast(self, limit: int = 100) -> List[Dict[str, str]]:
        """Fast method to get standard space list with minimal scoring."""
        try:
            spaces_url = f"{self.base_url}/wiki/rest/api/space"
            params = {
                'limit': limit,
                'start': 0,
                'expand': 'description.plain'
            }
            
            response = requests.get(spaces_url, headers=self.headers, params=params, timeout=30)
            
            if response.status_code != 200:
                logger.warning(f"Failed to fetch standard spaces: HTTP {response.status_code}")
                return []
            
            spaces_data = response.json()
            results = spaces_data.get('results', [])
            
            spaces_list = []
            for space in results:
                space_key = space.get('key', '')
                if space_key:
                    spaces_list.append({
                        'key': space_key,
                        'name': space.get('name', space_key),
                        'type': space.get('type', 'global'),
                        'user_activity_score': 5,  # Medium default score
                        'last_activity': ''
                    })
            
            return spaces_list
            
        except Exception as e:
            logger.error(f"Error fetching standard spaces: {str(e)}")
            return []

    def get_all_accessible_spaces_legacy(self) -> List[Dict[str, str]]:
        """Legacy method - get first batch of spaces for immediate availability."""
        try:
            logger.info("Fetching first batch of accessible spaces for immediate use...")
            
            result = self.get_accessible_spaces(batch_size=100, start=0)
            spaces = result.get("spaces", [])
            
            # Sort spaces alphabetically by name for better user experience
            spaces.sort(key=lambda x: x['name'].lower())
            
            logger.info(f"Successfully fetched {len(spaces)} accessible spaces (legacy method)")
            return spaces
                
        except Exception as e:
            logger.error(f"Error in legacy space fetch: {str(e)}")
            return []
    
    def clean_text(self, text: str) -> str:
        """Clean text by removing special characters and formatting issues."""
        if not text:
            return ""
        
        # Remove common HTML entities and special characters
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
        
        # Remove multiple whitespaces and normalize
        text = re.sub(r'\s+', ' ', text)
        text = text.strip()
        
        return text
    
    def _process_search_results(self, results: List[Dict]) -> List[Dict[str, Any]]:
        """Process search results from Confluence API."""
        documents = []
        
        for result in results:
            try:
                # Get content details from search response
                content_data = result.get('content', {})
                
                if not content_data:
                    continue
                    
                page_id = content_data.get('id')
                title = content_data.get('title', 'No Title')
                content_type = content_data.get('type', '')
                
                # Skip attachments and focus on content pages
                if (content_type == 'attachment' or 
                    '.pdf' in title.lower() or 
                    '.pptx' in title.lower() or 
                    '.docx' in title.lower() or
                    '.xlsx' in title.lower()):
                    continue
                
                # Get the excerpt from search result
                excerpt = result.get('excerpt', '')
                
                # Try to get full content via content API
                full_content = ""
                space_name = "Unknown Space"
                
                # PERFORMANCE OPTIMIZATION: Skip individual API calls for full content
                # The search API already provides excerpt which is sufficient for ranking
                # Full content can be fetched on-demand when user clicks on a document
                # This reduces 40 API calls × 0.5s = 20 seconds delay to near-instant
                # 
                # NOTE: If full content is critically needed, implement batch fetch or parallel requests
                if False:  # Disabled for performance - use excerpt instead
                    if page_id:
                        try:
                            content_url = f"{self.base_url}/wiki/rest/api/content/{page_id}"
                            content_params = {
                                'expand': 'body.storage,space,version'
                            }
                            content_response = requests.get(content_url, headers=self.headers, params=content_params)
                            
                            if content_response.status_code == 200:
                                content_details = content_response.json()
                                body = content_details.get('body', {}).get('storage', {}).get('value', '')
                                
                                # Extract clean text from HTML
                                if body:
                                    soup = BeautifulSoup(body, 'html.parser')
                                    full_content = soup.get_text(strip=True)
                                    full_content = self.clean_text(full_content)
                                
                                # Get space info from content details
                                space_info = content_details.get('space', {})
                                space_name = space_info.get('name', 'Unknown Space')
                            
                        except Exception as e:
                            logger.warning(f"Could not fetch full content for page {page_id}: {str(e)}")
                
                # If we couldn't get full content, use the excerpt
                if not full_content and excerpt:
                    full_content = self.clean_text(excerpt)
                
                # Fallback space name from search result
                if space_name == "Unknown Space":
                    space_info = content_data.get('space', {})
                    space_name = space_info.get('name', 'Unknown Space') if space_info else 'Unknown Space'
                
                # Construct web URL
                web_ui = content_data.get('_links', {}).get('webui', '') if content_data.get('_links') else ''
                if web_ui:
                    # Ensure the URL includes /wiki/ if it's missing
                    if '/wiki/' not in web_ui:
                        full_url = f"{self.base_url}/wiki{web_ui}"
                    else:
                        full_url = f"{self.base_url}{web_ui}"
                else:
                    full_url = f"{self.base_url}/wiki/spaces/{space_name}/pages/{page_id}" if page_id else ""
                
                # Only include documents with meaningful content
                if len(full_content) < 50:  # Skip very short content
                    continue
                
                document = {
                    'id': page_id,
                    'title': title,
                    'content': full_content,
                    'url': full_url,
                    'space': space_name,
                    'last_modified': content_data.get('version', {}).get('when', '') if content_data.get('version') else '',
                    'content_type': content_type
                }
                documents.append(document)
            
            except Exception as e:
                logger.warning(f"Error processing search result: {str(e)}")
                continue
        
        return documents
    
    def search_confluence_web_api(self, query: str, limit: int = 10, space_key: str = None, space_keys: List[str] = None) -> List[Dict[str, Any]]:
        """Search Confluence using the native web search API for best relevance.
        
        Args:
            query: Search query string
            limit: Maximum number of results
            space_key: Single space key (legacy parameter)
            space_keys: List of space keys for multi-space search (preferred)
        """
        try:
            # PRIORITY 1: Use Confluence's native web search (same as web interface)
            # Pass space_keys for optimized multi-space search with 'space IN' clause
            native_results = self._search_confluence_native(query, limit, space_key, space_keys)
            if native_results and len(native_results) >= limit / 2:
                logger.info(f"Native search found {len(native_results)} documents, using those")
                return native_results
            
            # PRIORITY 2: Fallback to CQL with improved strategies if native search fails
            logger.info("Native search insufficient, trying CQL strategies")
            
            # Clean and prepare query for CQL
            cleaned_query = query.strip()
            words = [word.strip() for word in cleaned_query.split() if word.strip()]
            
            # Filter out common stop words that create noise
            stop_words = {'how', 'to', 'do', 'in', 'the', 'a', 'an', 'is', 'are', 'was', 'were', 'for', 'of', 'at', 'by', 'with'}
            meaningful_words = [word for word in words if word.lower() not in stop_words and len(word) > 2]
            
            # Build FOCUSED search strategies
            search_strategies = []
            
            # Add space filter if specified
            space_filter = f' AND space = "{space_key}"' if space_key else ""
            
            if meaningful_words:
                # Strategy 1: Exact phrase search (highest priority)
                escaped_query = cleaned_query.replace('"', '\\"')
                search_strategies.append(f'text ~ "{escaped_query}"{space_filter}')
                
                # Strategy 2: Title search (very relevant)
                search_strategies.append(f'title ~ "{escaped_query}"{space_filter}')
                
                # Strategy 3: Meaningful words only (no stop words)
                if len(meaningful_words) >= 2:
                    meaningful_phrase = " ".join(meaningful_words)
                    escaped_phrase = meaningful_phrase.replace('"', '\\"')
                    search_strategies.append(f'text ~ "{escaped_phrase}" AND type = "page"{space_filter}')
                
                # Strategy 4: Individual meaningful words with AND (not OR) for precision
                if len(meaningful_words) >= 2:
                    word_conditions = []
                    for word in meaningful_words:
                        escaped_word = word.replace('"', '\\"')
                        word_conditions.append(f'text ~ "{escaped_word}"')
                    search_strategies.append(f'type = "page" AND (' + " AND ".join(word_conditions) + ')' + space_filter)
            
            search_url = f"{self.base_url}/wiki/rest/api/search"
            all_documents = []
            
            logger.info(f"Searching with {len(search_strategies)} CQL strategies for query: {query}")
            logger.info(f"Meaningful words extracted: {meaningful_words}")
            
            # Try each search strategy
            for i, cql_query in enumerate(search_strategies, 1):
                try:
                    params = {
                        'cql': cql_query,
                        'limit': limit,
                        'expand': 'content.space,content.version'
                    }
                    
                    logger.info(f"Strategy {i}: {cql_query}")
                    
                    response = requests.get(search_url, headers=self.headers, params=params, timeout=50)
                    
                    if response.status_code == 200:
                        search_results = response.json()
                        results = search_results.get('results', [])
                        
                        logger.info(f"Strategy {i} found {len(results)} raw results")
                        
                        if results:
                            strategy_docs = self._process_search_results(results)
                            logger.info(f"Strategy {i} processed {len(strategy_docs)} valid documents")
                            all_documents.extend(strategy_docs)
                            
                            # If we have enough results from early strategies, break
                            if i <= 2 and len(all_documents) >= limit:
                                logger.info(f"Strategy {i} provided sufficient results, breaking early")
                                break
                    else:
                        logger.warning(f"Strategy {i} failed with status {response.status_code}")
                        
                except requests.exceptions.Timeout:
                    logger.warning(f"Strategy {i} timed out")
                    continue
                except Exception as e:
                    logger.warning(f"Strategy {i} error: {str(e)}")
                    continue
            
            # Remove duplicates based on URL
            seen_urls = set()
            unique_documents = []
            for doc in all_documents:
                if doc['url'] not in seen_urls:
                    seen_urls.add(doc['url'])
                    unique_documents.append(doc)
            
            logger.info(f"Found {len(unique_documents)} unique documents after deduplication")
            
            # If we didn't get enough results, try REST API fallback
            if len(unique_documents) < limit:
                logger.info(f"Only found {len(unique_documents)} pages, trying REST API fallback...")
                additional_results = self.search_confluence_rest_api(query, limit, space_key)
                # Merge results, avoiding duplicates
                existing_urls = {doc['url'] for doc in unique_documents}
                for doc in additional_results:
                    if doc['url'] not in existing_urls:
                        unique_documents.append(doc)
            
            logger.info(f"Found {len(unique_documents)} total documents for query: {query}")
            return unique_documents[:limit*2]  # Return up to limit*2 results for filtering
        
        except requests.exceptions.RequestException as e:
            logger.error(f"HTTP error in web search: {str(e)}")
            # Fallback to REST API
            return self.search_confluence_rest_api(query, limit, space_key)
        except Exception as e:
            logger.error(f"Error in web search: {str(e)}")
            # Fallback to REST API
            return self.search_confluence_rest_api(query, limit, space_key)
    
    def _search_confluence_native(self, query: str, limit: int = 10, space_key: str = None, space_keys: List[str] = None) -> List[Dict[str, Any]]:
        """Use Confluence's native web search API (same as web interface).
        
        Args:
            query: Search query string
            limit: Maximum number of results
            space_key: Single space key (legacy parameter)
            space_keys: List of space keys for multi-space search (optimized with 'space IN' clause)
        """
        try:
            # This endpoint mimics what the web interface uses
            search_url = f"{self.base_url}/wiki/rest/api/search"
            
            # Build CQL using Confluence's native text search (NOT individual words)
            # Add space filter if specified
            space_filter = ""
            if space_keys and len(space_keys) > 1:
                # Multi-space: Use 'space IN (...)' for single query (OPTIMIZED - NO LOOP)
                space_list = ", ".join([f'"{key}"' for key in space_keys])
                space_filter = f' AND space IN ({space_list})'
                logger.info(f"Multi-space native search: {len(space_keys)} spaces")
            elif space_keys and len(space_keys) == 1:
                # Single space from list
                space_filter = f' AND space = "{space_keys[0]}"'
            elif space_key:
                # Single space (legacy parameter)
                space_filter = f' AND space = "{space_key}"'
            
            # Use siteSearch operator for best web-like results
            params = {
                'cql': f'siteSearch ~ "{query}"{space_filter}',
                'limit': limit * 2,  # Get more for filtering
                'expand': 'content.space,content.version'
            }
            
            logger.info(f"Native search: siteSearch ~ \"{query}\"{space_filter}")
            
            response = requests.get(search_url, headers=self.headers, params=params, timeout=50)
            
            if response.status_code == 200:
                search_results = response.json()
                results = search_results.get('results', [])
                
                logger.info(f"Native search found {len(results)} results")
                
                if results:
                    documents = self._process_search_results(results)
                    return documents
            else:
                logger.warning(f"Native search failed with status {response.status_code}")
                
        except Exception as e:
            logger.error(f"Native search error: {str(e)}")
        
        return []
    
    def get_relevant_documents(self, query: str, top_k: int = 10, space_key: str = None, space_keys: List[str] = None) -> List[Dict[str, Any]]:
        """Retrieve and rank relevant documents from Confluence.
        
        Args:
            query: Search query string
            top_k: Maximum number of documents to return
            space_key: Single space key (legacy parameter)
            space_keys: List of space keys for multi-space search (preferred - uses optimized 'space IN' clause)
        """
        documents = self.search_confluence_web_api(query, limit=top_k * 2, space_key=space_key, space_keys=space_keys)
        
        if not documents:
            logger.warning(f"No documents found for query: {query}")
            return []
        
        # Filter out documents with very short content
        filtered_documents = [doc for doc in documents if len(doc['content']) > 100]
        
        if not filtered_documents:
            logger.warning("No documents with sufficient content found")
            return documents[:top_k]  # Return original if filtering removes everything
        
        # If we have 5 or fewer documents, trust Confluence's native ordering
        if len(filtered_documents) <= 5:
            logger.info(f"Trusting Confluence's native ordering for {len(filtered_documents)} documents")
            return filtered_documents[:top_k]
        
        # Check if embeddings are available (64-bit Python with sentence-transformers)
        if self.embeddings is None:
            # 32-bit Python: Use Confluence's native ranking only (no hybrid scoring)
            logger.info("⚠️ Using Confluence's native ranking only (no semantic reranking)")
            relevant_docs = []
            for doc in filtered_documents[:top_k]:
                relevant_docs.append({
                    'title': doc['title'],
                    'content': doc['content'],
                    'url': doc['url'],
                    'space': doc['space'],
                    'id': doc['id'],
                    'similarity_score': 1.0  # Placeholder score for 32-bit compatibility
                })
            return relevant_docs
        
        try:
            # SEMANTIC SIMILARITY RANKING - ACTIVELY USED FOR SORTING RESULTS (64-bit Python only)
            # ====================================================================================
            # The similarity_score is used to calculate hybrid_score
            # which determines the final ranking of documents returned to the user.
            # 
            # Strategy: Use semantic similarity as intelligent TIE-BREAKER (20% weight)
            # - Preserves Confluence's native relevance ranking (80% weight)
            # - Improves ranking within similar-scored groups using semantic understanding
            # - Prevents overriding Confluence's sophisticated search algorithms
            
            logger.info(f"Applying semantic reranking to {len(filtered_documents)} documents (64-bit Python)")
            
            # Create embeddings
            # OPTIMIZATION: Reduce chars from 2000 to 500 for MUCH faster processing
            # - 500 chars captures title + first 2-3 paragraphs (sufficient for relevance)
            # - 4x faster embedding generation (2000→500 = 75% reduction)
            # - Reduces 30+ second delay to ~5-8 seconds for 40 documents
            texts = [doc['content'][:500] for doc in filtered_documents]
            
            logger.info(f"Encoding query + {len(texts)} documents (500 chars each)...")
            query_embedding = self.embeddings.encode([query])
            text_embeddings = self.embeddings.encode(texts)
            logger.info(f"✅ Embedding generation complete")
            
            # Calculate similarity scores using manual cosine similarity (no sklearn dependency)
            query_vec = query_embedding[0].tolist()
            similarities = []
            for text_embedding in text_embeddings:
                text_vec = text_embedding.tolist()
                similarity = cosine_similarity_manual(query_vec, text_vec)
                similarities.append(similarity)
            
            # Hybrid scoring: Give strong weight to Confluence's position (80%) and semantic similarity (20%)
            # This ensures we don't override Confluence's sophisticated ranking too much
            for idx, doc in enumerate(filtered_documents):
                # Position score: earlier results get higher scores (decaying from 1.0 to 0.1)
                position_score = max(0.1, 1.0 - (idx / len(filtered_documents)))
                
                # Semantic score (normalized 0-1) - USED FOR RANKING
                semantic_score = float(similarities[idx])
                
                # Hybrid score: 80% position (Confluence's relevance), 20% semantic
                # THIS IS THE SCORE USED TO SORT DOCUMENTS BEFORE RETURNING
                hybrid_score = (0.8 * position_score) + (0.2 * semantic_score)
                
                doc['similarity_score'] = semantic_score  # Shown in UI AND used for sorting
                doc['hybrid_score'] = hybrid_score  # Primary sort key
            
            # Sort by hybrid score (Confluence relevance + semantic similarity)
            # This sorting operation uses the calculated hybrid_score to reorder documents
            # Documents are ranked by: 80% Confluence position + 20% semantic similarity
            filtered_documents.sort(key=lambda x: x['hybrid_score'], reverse=True)
            
            # Return top-k documents with similarity_score (used for sorting AND display)
            relevant_docs = []
            for doc in filtered_documents[:top_k]:
                relevant_docs.append({
                    'title': doc['title'],
                    'content': doc['content'],
                    'url': doc['url'],
                    'space': doc['space'],
                    'id': doc['id'],
                    'similarity_score': doc['similarity_score']  # Display semantic score
                })
            
            logger.info(f"Returning {len(relevant_docs)} relevant documents with hybrid ranking")
            return relevant_docs
        
        except Exception as e:
            logger.error(f"Error in semantic reranking: {str(e)}")
            # Fallback to Confluence's native ordering
            logger.info("Falling back to Confluence's native ordering")
            return filtered_documents[:top_k]
    
    def search_confluence_rest_api(self, query: str, limit: int = 10, space_key: str = None) -> List[Dict[str, Any]]:
        """Fallback search using REST API endpoints when web search fails."""
        try:
            # Try the content search endpoint
            search_url = f"{self.base_url}/wiki/rest/api/content/search"
            
            # Add space filter if specified
            space_filter = f' and space = "{space_key}"' if space_key else ""
            
            params = {
                'cql': f'text ~ "{query}" and type = "page"{space_filter}',
                'limit': limit,
                'expand': 'body.storage,space,version'
            }
            
            logger.info(f"Trying REST API fallback with URL: {search_url}")
            
            response = requests.get(search_url, headers=self.headers, params=params)
            response.raise_for_status()
            
            search_results = response.json()
            documents = []
            
            results = search_results.get('results', [])
            
            for result in results:
                try:
                    page_id = result.get('id')
                    title = result.get('title', 'No Title')
                    content_type = result.get('type', '')
                    
                    # Skip attachments
                    if (content_type == 'attachment' or 
                        '.pdf' in title.lower() or 
                        '.pptx' in title.lower() or 
                        '.docx' in title.lower()):
                        continue
                    
                    # Get body content
                    body = result.get('body', {}).get('storage', {}).get('value', '') if result.get('body') else ''
                    
                    # Extract clean text from HTML
                    full_content = ""
                    if body:
                        soup = BeautifulSoup(body, 'html.parser')
                        full_content = soup.get_text(strip=True)
                        full_content = self.clean_text(full_content)
                    
                    # Skip very short content
                    if len(full_content) < 50:
                        continue
                    
                    # Get space info
                    space_info = result.get('space', {})
                    space_name = space_info.get('name', 'Unknown Space') if space_info else 'Unknown Space'
                    
                    # Construct web URL
                    web_ui = result.get('_links', {}).get('webui', '') if result.get('_links') else ''
                    if web_ui:
                        # Ensure the URL includes /wiki/ if it's missing
                        if '/wiki/' not in web_ui:
                            full_url = f"{self.base_url}/wiki{web_ui}"
                        else:
                            full_url = f"{self.base_url}{web_ui}"
                    else:
                        full_url = f"{self.base_url}/wiki/spaces/{space_name}/pages/{page_id}" if page_id else ""
                    
                    document = {
                        'id': page_id,
                        'title': title,
                        'content': full_content,
                        'url': full_url,
                        'space': space_name,
                        'last_modified': result.get('version', {}).get('when', '') if result.get('version') else '',
                        'content_type': content_type
                    }
                    documents.append(document)
                
                except Exception as e:
                    logger.warning(f"Error processing REST API fallback result: {str(e)}")
                    continue
            
            logger.info(f"REST API fallback found {len(documents)} documents for query: {query}")
            return documents
            
        except Exception as e:
            logger.error(f"Alternative search failed: {str(e)}")
            return []