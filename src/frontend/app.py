import streamlit as st
import requests
import json
from typing import List, Dict, Any
import os
import sys
import streamlit.components.v1 as components

# Add parent directory to path for imports
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Configure Streamlit page
st.set_page_config(
    page_title="Confluence Knowledge Base QA",
    page_icon="📚",
    layout="wide",
    initial_sidebar_state="expanded"
)

# API base URL
API_BASE_URL = "http://localhost:8000"

def check_api_health():
    """Check if the FastAPI backend is running."""
    try:
        response = requests.get(f"{API_BASE_URL}/")
        return response.status_code == 200
    except:
        return False

def get_available_spaces(user_focused: bool = True) -> List[Dict[str, str]]:
    """Get first batch of available Confluence spaces for immediate use.
    
    Args:
        user_focused: If True, prioritize recently accessed spaces for the current user
    """
    try:
        params = {"user_focused": user_focused}
        response = requests.get(f"{API_BASE_URL}/spaces", params=params, timeout=50)
        response.raise_for_status()
        result = response.json()
        
        # Store metadata about user-focused results
        if 'spaces_metadata' not in st.session_state:
            st.session_state.spaces_metadata = {}
        
        st.session_state.spaces_metadata['user_focused'] = result.get("user_focused", False)
        st.session_state.spaces_metadata['total_fetched'] = result.get("total_fetched", 0)
        
        return result.get("spaces", [])
    except Exception as e:
        st.error(f"❌ Error fetching initial spaces: {str(e)}")
        return []

def load_spaces_batch(start: int, limit: int = 100, user_focused: bool = True) -> Dict[str, Any]:
    """Load a batch of spaces for progressive loading.
    
    Args:
        start: Starting index for pagination
        limit: Number of spaces to fetch
        user_focused: If True, prioritize recently accessed spaces for the current user
    """
    try:
        params = {
            "start": start, 
            "limit": limit,
            "user_focused": user_focused
        }
        response = requests.get(f"{API_BASE_URL}/spaces/batch", params=params, timeout=50)
        response.raise_for_status()
        result = response.json()
        
        # Update metadata
        if 'spaces_metadata' not in st.session_state:
            st.session_state.spaces_metadata = {}
        
        st.session_state.spaces_metadata['user_focused'] = result.get("user_focused", False)
        
        return result
    except Exception as e:
        st.error(f"❌ Error fetching spaces batch: {str(e)}")
        return {"spaces": [], "has_more": False, "total_fetched": 0}

def load_all_spaces_progressively():
    """Load user-focused spaces progressively in the background - with intelligent throttling."""
    import time
    
    # Initialize session state variables
    if 'spaces_loading_complete' not in st.session_state:
        st.session_state.spaces_loading_complete = False
    if 'spaces_loading_progress' not in st.session_state:
        st.session_state.spaces_loading_progress = 0
    if 'all_spaces_loaded' not in st.session_state:
        st.session_state.all_spaces_loaded = []
    if 'last_batch_load_time' not in st.session_state:
        st.session_state.last_batch_load_time = 0
    if 'user_focused_loading' not in st.session_state:
        st.session_state.user_focused_loading = True
    
    # If already loading complete, return
    if st.session_state.spaces_loading_complete:
        return
    
    # For user-focused loading, we typically get all relevant spaces in the first call
    # Check if we already have user-focused results
    metadata = st.session_state.get('spaces_metadata', {})
    if metadata.get('user_focused', False) and len(st.session_state.all_spaces_loaded) > 0:
        # User-focused results are typically complete in first batch
        st.session_state.spaces_loading_complete = True
        return
    
    # Throttle loading - only load a new batch every 5 seconds
    current_time = time.time()
    if current_time - st.session_state.last_batch_load_time < 5:
        return
    
    # Load next batch only if we have less than 200 spaces loaded
    current_count = len(st.session_state.all_spaces_loaded)
    if current_count >= 200:  # Limit to 200 spaces for performance
        st.session_state.spaces_loading_complete = True
        return
    
    try:
        # Use user-focused loading for progressive loading as well
        batch_result = load_spaces_batch(
            start=current_count, 
            limit=100, 
            user_focused=st.session_state.user_focused_loading
        )
        st.session_state.last_batch_load_time = current_time
        
        new_spaces = batch_result.get("spaces", [])
        if new_spaces:
            # Add new spaces, avoiding duplicates
            existing_keys = {space['key'] for space in st.session_state.all_spaces_loaded}
            for space in new_spaces:
                if space['key'] not in existing_keys:
                    st.session_state.all_spaces_loaded.append(space)
            
            # Sort alphabetically
            st.session_state.all_spaces_loaded.sort(key=lambda x: x['name'].lower())
            
            # Update available spaces with the expanded list
            st.session_state.available_spaces = st.session_state.all_spaces_loaded.copy()
        
        # Check if loading is complete
        if not batch_result.get("has_more", False) or len(new_spaces) == 0:
            st.session_state.spaces_loading_complete = True
            st.session_state.spaces_loading_progress = len(st.session_state.all_spaces_loaded)
    
    except Exception as e:
        # If there's an error, stop progressive loading
        st.session_state.spaces_loading_complete = True

def search_knowledge_base(query: str, space_keys: List[str] = None, search_scope: str = "organization") -> Dict[str, Any]:
    """Search the knowledge base via API.
    
    Args:
        query: The search query
        space_keys: Optional list of space keys to filter by. If None or empty, search all spaces.
        search_scope: "organization" (all org), "user_spaces" (all frequent), or "selected_spaces" (user-selected spaces)
    """
    try:
        payload = {
            "query": query,
            "search_scope": search_scope
        }
        if space_keys:
            # Backend expects space_key (singular) for now
            # For multiple spaces, we'll pass comma-separated keys
            # or send as list if backend supports it
            if isinstance(space_keys, list) and len(space_keys) > 0:
                # Join multiple space keys with comma for backend processing
                payload["space_key"] = ",".join(space_keys)
            
        response = requests.post(
            f"{API_BASE_URL}/search",
            json=payload,
            timeout=300
        )
        response.raise_for_status()
        return response.json()
        
    except Exception as e:
        st.error(f"❌ Search error: {str(e)}")
        return {}

def summarize_documents(documents: List[Dict]) -> Dict[str, Any]:
    """Summarize the search results via API."""
    try:
        payload = {"documents": documents}
        response = requests.post(
            f"{API_BASE_URL}/summarize",
            json=payload,
            timeout=300
        )
        response.raise_for_status()
        return response.json()
        
    except Exception as e:
        st.error(f"❌ Summarization error: {str(e)}")
        return {}

def ask_followup_question(question: str, context: str = None) -> Dict[str, Any]:
    """Ask a follow-up question via API.
    
    Args:
        question: The follow-up question
        context: Optional context string. If None, backend will use conversation_context documents.
    """
    try:
        payload = {
            "question": question
        }
        # Only include context if provided (for single doc Q&A)
        # For multi-doc follow-up, omit context so backend fetches full content
        if context:
            payload["context"] = context
            
        response = requests.post(
            f"{API_BASE_URL}/followup",
            json=payload,
            timeout=300
        )
        response.raise_for_status()
        return response.json()
        
    except Exception as e:
        st.error(f"❌ Follow-up error: {str(e)}")
        return {}

def ask_followup_question_for_doc(question: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """Ask a question about a single document (with full content fetch)."""
    try:
        payload = {
            "question": question,
            "doc_id": doc.get('id'),
            "doc_title": doc.get('title'),
            "doc_url": doc.get('url'),
            "doc_space": doc.get('space'),
            "doc_content": doc.get('content', '')  # Send excerpt, backend will fetch full if needed
        }
        response = requests.post(
            f"{API_BASE_URL}/followup_single_doc",
            json=payload,
            timeout=300
        )
        response.raise_for_status()
        return response.json()
        
    except Exception as e:
        st.error(f"❌ Follow-up error: {str(e)}")
        return {}

def scroll_to_element(element_id: str):
    """Create a simple and reliable JavaScript scroll function."""
    scroll_script = f"""
    <script>
        function executeScroll() {{
            const targetElement = document.getElementById('{element_id}');
            if (targetElement) {{
                console.log('Scrolling to element: {element_id}');
                
                // Add highlight effect
                targetElement.style.backgroundColor = 'rgba(76, 175, 80, 0.15)';
                targetElement.style.border = '2px solid rgba(76, 175, 80, 0.3)';
                targetElement.style.borderRadius = '4px';
                targetElement.style.transition = 'all 0.3s ease';
                
                // Scroll with offset for better visibility
                const elementRect = targetElement.getBoundingClientRect();
                const offset = 100; // 100px from top
                
                window.scrollTo({{
                    top: window.pageYOffset + elementRect.top - offset,
                    behavior: 'smooth'
                }});
                
                // Remove highlight after scrolling
                setTimeout(() => {{
                    targetElement.style.backgroundColor = '';
                    targetElement.style.border = '';
                    targetElement.style.borderRadius = '';
                }}, 2000);
                
                return true;
            }}
            console.log('Element not found: {element_id}');
            return false;
        }}
        
        // Multiple attempts with different timings for Streamlit
        setTimeout(executeScroll, 100);   // Quick attempt
        setTimeout(executeScroll, 600);   // After Streamlit rendering
        setTimeout(executeScroll, 1200);  // Final fallback
    </script>
    """
    components.html(scroll_script, height=0)

def create_scroll_anchor(anchor_id: str, title: str = ""):
    """Create a visible, reliable scroll anchor."""
    anchor_html = f'''
    <div id="{anchor_id}" style="
        height: 20px; 
        width: 100%; 
        margin-top: 20px;
        margin-bottom: 10px;
        position: relative;
        background-color: transparent;
        border-top: 2px solid transparent;
    "></div>
    '''
    st.markdown(anchor_html, unsafe_allow_html=True)

def main():
    """Main application function."""
    
    # App header
    st.title("📚 Confluence Knowledge Base QA")
    st.markdown("Ask questions and get answers from your Confluence knowledge base")
    
    # Check Python architecture and show warning for 32-bit
    import struct
    is_32_bit = struct.calcsize("P") * 8 == 32
    if is_32_bit:
        st.warning("⚠️ **32-bit Python detected** - Running in compatibility mode (native Confluence ranking only, no hybrid scoring)")
    
    # Check API health
    if not check_api_health():
        st.error("❌ Backend API is not running. Please start the FastAPI server.")
        st.stop()
    
    # Initialize session state
    if 'available_spaces' not in st.session_state:
        st.session_state.available_spaces = []
    if 'search_results' not in st.session_state:
        st.session_state.search_results = None
    if 'current_query' not in st.session_state:
        st.session_state.current_query = ""
    if 'current_search_scope' not in st.session_state:
        st.session_state.current_search_scope = ""
    if 'chat_history' not in st.session_state:
        st.session_state.chat_history = []
    if 'context_documents' not in st.session_state:
        st.session_state.context_documents = []
    if 'spaces_initial_loaded' not in st.session_state:
        st.session_state.spaces_initial_loaded = False
    if 'spaces_load_timestamp' not in st.session_state:
        st.session_state.spaces_load_timestamp = None
    if 'show_followup_chat' not in st.session_state:
        st.session_state.show_followup_chat = False
    # Track which section is currently active (for auto-collapse)
    if 'active_section' not in st.session_state:
        st.session_state.active_section = None  # Values: 'chat_history', 'single_doc_{idx}', 'multi_doc_chat'
    # Use timestamp/counter instead of boolean for scroll triggers to force re-execution each time
    if 'scroll_to_summary' not in st.session_state:
        st.session_state.scroll_to_summary = 0  # Changed from False to counter
    if 'scroll_to_chat' not in st.session_state:
        st.session_state.scroll_to_chat = False
    if 'scroll_to_new_answer' not in st.session_state:
        st.session_state.scroll_to_new_answer = False
    if 'scroll_to_results' not in st.session_state:
        st.session_state.scroll_to_results = False
    if 'single_doc_chat_active' not in st.session_state:
        st.session_state.single_doc_chat_active = False
    if 'single_doc_context' not in st.session_state:
        st.session_state.single_doc_context = None
    if 'single_doc_index' not in st.session_state:
        st.session_state.single_doc_index = None
    if 'scroll_to_single_doc_chat' not in st.session_state:
        st.session_state.scroll_to_single_doc_chat = False
    
    # Load initial batch of spaces for immediate use - prioritizing user-accessed spaces
    # Only reload if not loaded OR if explicitly requested (NOT on session timeout)
    # Cache duration: More than 1 day (24 hours = 86400 seconds)
    import time
    current_time = time.time()
    cache_duration = 86400  # 24 hours in seconds
    
    # Check if spaces need to be reloaded
    should_reload_spaces = (
        not st.session_state.spaces_initial_loaded or 
        st.session_state.spaces_load_timestamp is None or
        (current_time - st.session_state.spaces_load_timestamp) > cache_duration
    )
    
    if should_reload_spaces:
        with st.spinner("🔍 Loading your frequently accessed spaces..."):
            st.session_state.available_spaces = get_available_spaces(user_focused=True)
            st.session_state.all_spaces_loaded = st.session_state.available_spaces.copy()
            st.session_state.spaces_initial_loaded = True
            st.session_state.spaces_load_timestamp = current_time  # Track when loaded
            
            # Show user feedback about the loading approach
            metadata = st.session_state.get('spaces_metadata', {})
            if metadata.get('user_focused', False):
                st.success(f"✅ Loaded {len(st.session_state.available_spaces)} spaces based on your recent activity!")
            else:
                st.info(f"📋 Loaded {len(st.session_state.available_spaces)} available spaces")
    
    # Start progressive loading of all spaces in background (only if not complete)
    if not st.session_state.get('spaces_loading_complete', False):
        load_all_spaces_progressively()
    
    # Main interface
    st.header("🔍 Search Knowledge Base")
    
    # Create two columns
    col1, col2 = st.columns([3, 1])
    
    with col1:
        # Search input
        query = st.text_input(
            "Enter your question:",
            placeholder="e.g., How to configure SSL certificates?",
            key="search_query"
        )
    
    with col2:
        # Space selection with multi-select support
        if st.session_state.available_spaces:
            # Create space name to key mapping
            space_name_to_key = {space['name']: space['key'] for space in st.session_state.available_spaces}
            space_options = [space['name'] for space in st.session_state.available_spaces]
            
            # Multi-select for spaces
            selected_spaces = st.multiselect(
                "Filter by space(s):",
                options=space_options,
                default=[],  # No spaces selected by default = search all
                help="Select one or more spaces to filter. Leave empty to search all spaces.",
                key="space_filter"
            )
            
            # Get space keys for selected spaces
            selected_space_keys = []
            if selected_spaces:
                selected_space_keys = [space_name_to_key[name] for name in selected_spaces]
                st.caption(f"🔍 Searching in {len(selected_space_keys)} space(s)")
            else:
                st.caption("🔍 Searching in all spaces")
        else:
            selected_spaces = []
            selected_space_keys = []
            st.info("No spaces loaded")
    
    # Search buttons - Three options for different search scopes
    st.markdown("### Search Options")
    col_search1, col_search2, col_search3 = st.columns(3)
    
    with col_search1:
        broad_search = st.button(
            "🌐 Broader Search\n(Across Organization)", 
            type="primary", 
            use_container_width=True,
            help="Search across all accessible spaces in your Confluence organization"
        )
    
    with col_search2:
        # Get ALL frequent spaces from the dropdown for narrow search
        all_frequent_spaces = st.session_state.available_spaces
        narrow_search = st.button(
            "🎯 Narrow Search\n(All Frequent Spaces)", 
            type="secondary", 
            use_container_width=True,
            help=f"Search across ALL {len(all_frequent_spaces)} frequent spaces from the dropdown. More focused results from your frequently accessed spaces.",
            disabled=False  # Always enabled since we have frequent spaces loaded
        )
    
    with col_search3:
        # Selected spaces search - enabled when 1 or more spaces are selected
        # Dynamic button label showing count of selected spaces
        num_selected = len(selected_space_keys)
        if num_selected == 0:
            button_label = "📌 Selected Search\n(Select spaces first)"
            help_text = "Search only in your selected space(s). Select at least one space to enable."
        elif num_selected == 1:
            button_label = f"📌 Selected Search\n({num_selected} space)"
            selected_names = ", ".join(selected_space_keys[:3])
            help_text = f"Search only in your selected space(s). Will search in: {selected_names}"
        else:
            button_label = f"📌 Selected Search\n({num_selected} spaces)"
            selected_names = ", ".join(selected_space_keys[:3])
            ellipsis = " ..." if num_selected > 3 else ""
            help_text = f"Search only in your selected space(s). Will search in: {selected_names}{ellipsis}"
        
        selected_search = st.button(
            button_label, 
            type="secondary", 
            use_container_width=True,
            help=help_text,
            disabled=(num_selected == 0)  # Enable when at least 1 space selected
        )
    
    # Handle search button clicks
    if broad_search or narrow_search or selected_search:
        if query:
            # Determine search scope and space keys to use
            if selected_search:
                search_scope = "selected_spaces"
                if len(selected_space_keys) == 1:
                    scope_label = f"📌 SELECTED ({selected_space_keys[0]})"
                else:
                    scope_label = f"📌 SELECTED ({len(selected_space_keys)} spaces)"
                spaces_to_search = selected_space_keys  # User-selected spaces
            elif narrow_search:
                search_scope = "user_spaces"
                # Use ALL frequent spaces from dropdown (not just selected ones)
                all_frequent_space_keys = [space['key'] for space in all_frequent_spaces]
                spaces_to_search = all_frequent_space_keys
                scope_label = f"🎯 NARROW (all {len(spaces_to_search)} frequent spaces)"
            else:  # broad_search
                search_scope = "organization"
                scope_label = "🌐 BROAD (organization-wide)"
                spaces_to_search = None  # No filter for organization-wide
            
            # Show a brief info if there's existing context that will be cleared
            if st.session_state.chat_history or st.session_state.show_followup_chat:
                st.info("🔄 Starting fresh search - previous context and chat history will be cleared.")
            
            # Show search scope info
            if selected_search:
                if len(selected_space_keys) == 1:
                    st.info(f"📌 Performing SELECTED SEARCH in '{selected_space_keys[0]}'")
                else:
                    st.info(f"📌 Performing SELECTED SEARCH across {len(selected_space_keys)} selected spaces: {', '.join(selected_space_keys[:3])}{' ...' if len(selected_space_keys) > 3 else ''}")
            elif narrow_search:
                st.info(f"🎯 Performing NARROW search across ALL {len(spaces_to_search)} frequent spaces")
            else:  # broad_search
                st.info(f"🌐 Performing BROAD search across entire organization")
            
            with st.spinner(f"Searching knowledge base ({scope_label})..."):
                try:
                    # Clear previous context and chat history when new search is performed
                    st.session_state.chat_history = []
                    st.session_state.context_documents = []
                    st.session_state.show_followup_chat = False
                    st.session_state.scroll_to_summary = 0  # Reset counter
                    st.session_state.scroll_to_chat = False
                    st.session_state.scroll_to_new_answer = False
                    # Also clear single-doc chat state
                    st.session_state.single_doc_chat_active = False
                    st.session_state.single_doc_context = None
                    st.session_state.single_doc_index = None
                    st.session_state.scroll_to_single_doc_chat = False
                    
                    # Search with appropriate scope
                    results = search_knowledge_base(
                        query, 
                        spaces_to_search,
                        search_scope
                    )
                    st.session_state.search_results = results
                    st.session_state.current_query = query
                    st.session_state.current_search_scope = scope_label  # Track for display
                    
                    # Scroll to results section after search
                    if results.get('documents'):
                        st.session_state.scroll_to_results = True
                except Exception as e:
                    st.error(f"Search failed: {str(e)}")
    
    # Display results
    if st.session_state.search_results:
        results = st.session_state.search_results
        
        # Anchor for scrolling to results
        st.markdown('<div id="search-results-section"></div>', unsafe_allow_html=True)
        
        # Show current query and search scope
        query_text = f"📝 Results for: **{st.session_state.current_query}**"
        if st.session_state.current_search_scope:
            query_text += f" ({st.session_state.current_search_scope})"
        st.info(query_text)
        
        # Show answer if available
        if results.get('answer'):
            st.success("🎯 **Answer:**")
            st.markdown(results['answer'])
            
            # Store context for follow-up questions
            st.session_state.context_documents = results.get('documents', [])
        
        # Show source documents (whether answer exists or not)
        if results.get('documents'):
            st.markdown("---")
            st.markdown("📄 **Source Documents** (ranked by relevance):")
            
            # Show helpful message if no answer was generated
            if not results.get('answer'):
                st.info("💡 **Found relevant documents. Use the actions below to get a summary or ask questions.**")
            
            for i, doc in enumerate(results['documents'], 1):
                with st.expander(f"📄 #{i} - {doc.get('title', 'Document')}"):
                    # HIDDEN: Don't display content preview (may contain search highlighting markers like @@@hl@@@)
                    # Full clean content will be fetched when user clicks Summarize or Ask Question
                    # This provides better UX by hiding technical artifacts from search API
                    
                    # Show helpful info instead of raw content
                    st.info("💡 Click **Summarize** to get a concise overview, or **Ask Question** to interact with this document.")
                    
                    # Document metadata and actions in columns
                    col1, col2, col3 = st.columns([1, 1, 1])
                    
                    with col1:
                        st.markdown(f"**Space:** {doc.get('space', 'Unknown')}")
                        if doc.get('url'):
                            st.markdown(f"[📎 Open in Confluence]({doc['url']})")
                    
                    with col2:
                        # Per-document Summarize button
                        if st.button(f"📝 Summarize", key=f"summarize_doc_{i}", use_container_width=True, help="Summarize this document only (uses full 7500 chars context)"):
                            with st.spinner(f"Summarizing document {i}..."):
                                # Pass only this single document to the API
                                # Use full document content (up to 7500 chars) by passing the doc in a list
                                single_doc = [doc]
                                # Call API with specific documents parameter
                                try:
                                    response = requests.post(
                                        f"{API_BASE_URL}/summarize",
                                        json={"documents": single_doc},
                                        timeout=300
                                    )
                                    response.raise_for_status()
                                    summary_result = response.json()
                                    
                                    if summary_result.get('summary'):
                                        # Add to chat history with document identifier
                                        st.session_state.chat_history.append({
                                            'type': 'single_doc_summary',
                                            'doc_title': doc.get('title', 'Document'),
                                            'doc_index': i,
                                            'content': summary_result['summary'],
                                            'timestamp': 'now'
                                        })
                                        # Set this as the active section (collapse others)
                                        st.session_state.active_section = 'chat_history'
                                        # Increment counter to force scroll each time
                                        st.session_state.scroll_to_summary += 1
                                        st.rerun()
                                except Exception as e:
                                    st.error(f"❌ Summarization error: {str(e)}")
                    
                    with col3:
                        # Per-document Ask Question button
                        if st.button(f"💬 Ask Question", key=f"ask_doc_{i}", use_container_width=True, help="Ask a question about this document only"):
                            # Store the single document context and show chat for it
                            st.session_state.single_doc_chat_active = True
                            st.session_state.single_doc_context = doc
                            st.session_state.single_doc_index = i
                            # Set this as active section (collapse others)
                            st.session_state.active_section = f'single_doc_{i}'
                            # Use a dedicated scroll flag for single-doc chat
                            st.session_state.scroll_to_single_doc_chat = True
                            # Show brief success message
                            st.success(f"✅ Opening chat for: {doc.get('title', 'Document')[:50]}...")
                            st.rerun()
        
        # Action buttons
        if results.get('documents'):
            st.markdown("---")
            st.markdown("### 🎬 Actions")
            
            col1, col2, col3 = st.columns(3)
            
            with col1:
                if st.button("📄 Summarize", use_container_width=True, help="Get a concise summary of all retrieved documents"):
                    with st.spinner("Generating summary..."):
                        # Call API without documents parameter to use conversation context (all documents)
                        try:
                            response = requests.post(
                                f"{API_BASE_URL}/summarize",
                                json={},  # No documents - will use conversation_context
                                timeout=300
                            )
                            response.raise_for_status()
                            summary_result = response.json()
                            
                            if summary_result.get('summary'):
                                # Check if there's already a summary, replace it
                                summary_exists = False
                                for i, item in enumerate(st.session_state.chat_history):
                                    if item['type'] == 'summary':
                                        st.session_state.chat_history[i] = {
                                            'type': 'summary',
                                            'content': summary_result['summary'],
                                            'timestamp': 'now'
                                        }
                                        summary_exists = True
                                        break
                                
                                # If no existing summary, add new one
                                if not summary_exists:
                                    st.session_state.chat_history.append({
                                        'type': 'summary',
                                        'content': summary_result['summary'],
                                        'timestamp': 'now'
                                    })
                                
                                # Set this as the active section (collapse others)
                                st.session_state.active_section = 'chat_history'
                                # Increment counter to force scroll each time (not boolean)
                                st.session_state.scroll_to_summary += 1
                                # Force immediate rerun to show content and then scroll
                                st.rerun()
                        except Exception as e:
                            st.error(f"❌ Summarization error: {str(e)}")
            
            with col2:
                if st.button("❓ Start Follow-up Chat", use_container_width=True, help="Open chat interface for follow-up questions"):
                    st.session_state.show_followup_chat = True
                    # Set multi-doc chat as active section (collapse others)
                    st.session_state.active_section = 'multi_doc_chat'
                    st.session_state.scroll_to_chat = True
                    # Force immediate rerun to show content and then scroll
                    st.rerun()
            
            with col3:
                if st.button("🗑️ Clear Context", use_container_width=True, help="Clear all chat history and start fresh"):
                    st.session_state.chat_history = []
                    st.session_state.context_documents = []
                    st.session_state.search_results = None
                    st.session_state.current_query = ""
                    st.session_state.show_followup_chat = False
                    st.session_state.scroll_to_summary = 0  # Reset counter
                    st.session_state.scroll_to_chat = False
                    st.session_state.scroll_to_new_answer = False
                    # Also clear single-doc chat state
                    st.session_state.single_doc_chat_active = False
                    st.session_state.single_doc_context = None
                    st.session_state.single_doc_index = None
                    st.session_state.scroll_to_single_doc_chat = False
                    st.rerun()
    
    # Display chat history in collapsible expander
    if st.session_state.chat_history:
        st.markdown("---")
        
        # Create enhanced anchor for scrolling
        st.markdown('<div id="chat-history-section" class="scroll-anchor"></div>', unsafe_allow_html=True)
        
        # Collapsible expander for Chat History - auto-expand if this is the active section
        chat_expanded = st.session_state.active_section == 'chat_history'
        
        with st.expander(f"💬 Chat History ({len(st.session_state.chat_history)} items)", expanded=chat_expanded):
            for i, chat_item in enumerate(st.session_state.chat_history):
                if chat_item['type'] == 'summary':
                    # Create anchor for summary scrolling
                    create_scroll_anchor(f"summary-section-{i}", f"Summary {i+1}")
                    with st.expander(f"📄 Summary #{i+1}", expanded=True):
                        st.markdown(chat_item['content'])
                        
                        # Show source documents for summary
                        if st.session_state.search_results and st.session_state.search_results.get('documents'):
                            st.markdown("---")
                            st.markdown("**📚 Source Documents:**")
                            docs = st.session_state.search_results['documents'][:5]
                            
                            for idx, doc in enumerate(docs):
                                st.markdown(
                                    f"""
                                    <div style="margin: 5px 0; padding: 8px; background-color: #fafafa; border-radius: 5px; border-left: 3px solid #4caf50;">
                                        <a href="{doc['url']}" target="_blank" style="text-decoration: none; color: #1976d2;">
                                            📄 <strong>{doc['title']}</strong>
                                        </a>
                                        <span style="color: #666; font-size: 0.85em;"> - Space: {doc.get('space', 'Unknown')}</span>
                                    </div>
                                    """, 
                                    unsafe_allow_html=True
                                )
                
                elif chat_item['type'] == 'single_doc_summary':
                    with st.expander(f"📝 Document {chat_item['doc_index']} Summary: {chat_item['doc_title']}", expanded=i == len(st.session_state.chat_history)-1):
                        st.markdown(f"**Summary of:** {chat_item['doc_title']}")
                        st.markdown(chat_item['content'])
                        st.caption(f"Generated from single document (Document #{chat_item['doc_index']})")
                
                elif chat_item['type'] == 'single_doc_qa':
                    with st.expander(f"💬 Document {chat_item['doc_index']} Q&A: {chat_item['question'][:50]}...", expanded=i == len(st.session_state.chat_history)-1):
                        st.markdown(f"**Document:** {chat_item['doc_title']} (#{chat_item['doc_index']})")
                        st.markdown(f"**Q:** {chat_item['question']}")
                        st.markdown(f"**A:** {chat_item['answer']}")
                
                elif chat_item['type'] == 'followup':
                    with st.expander(f"❓ Follow-up #{i+1}: {chat_item['question']}", expanded=i == len(st.session_state.chat_history)-1):
                        st.markdown(f"**Q:** {chat_item['question']}")
                        st.markdown(f"**A:** {chat_item['answer']}")
                        
                        # Show source links if available
                        if 'source_links' in chat_item and chat_item['source_links']:
                            st.markdown("**📚 Sources:**")
                            source_cols = st.columns(min(3, len(chat_item['source_links'])))
                            for idx, link in enumerate(chat_item['source_links'][:3]):
                                with source_cols[idx % 3]:
                                    st.markdown(f"[📄 {link['title']}]({link['url']})")
    
    # Handle scrolling to summary AFTER chat history is rendered
    # This must be OUTSIDE the chat_history block to trigger after content is displayed
    # Use counter (not boolean) to force re-execution each time
    scroll_counter = st.session_state.get('scroll_to_summary', 0)
    if scroll_counter > 0:
        # Use components.html() WITHOUT key parameter (that causes TypeError)
        # Embed unique counter in HTML/JS itself for uniqueness
        # CRITICAL: Do NOT use key parameter - it's not supported by components.html()
        scroll_script = f"""
        <script>
            // Access parent window from Streamlit iframe
            const parentWindow = window.parent;
            const parentDocument = parentWindow.document;
            
            // Unique function name with counter to force re-execution
            // This ensures each summary click triggers a new scroll
            function scrollToSummary_{scroll_counter}() {{
                console.log('Attempting to scroll to summary section (execution #{scroll_counter})...');
                
                // Find Chat History heading or expander in parent document
                const headings = parentDocument.querySelectorAll('h3');
                let target = null;
                for (let h of headings) {{
                    if (h.textContent.includes('Chat History')) {{
                        target = h;
                        break;
                    }}
                }}
                
                // Fallback: try to find by id
                if (!target) {{
                    target = parentDocument.getElementById('chat-history-section');
                }}
                
                // Second fallback: find any expander with Chat History
                if (!target) {{
                    const expanders = parentDocument.querySelectorAll('[data-testid="stExpander"]');
                    for (let exp of expanders) {{
                        if (exp.textContent.includes('Chat History')) {{
                            target = exp;
                            break;
                        }}
                    }}
                }}
                
                if (target) {{
                    console.log('Found chat history target, scrolling...');
                    
                    // Scroll to the target
                    target.scrollIntoView({{
                        behavior: 'smooth',
                        block: 'start'
                    }});
                    
                    // Add highlight effect
                    target.style.backgroundColor = 'rgba(76, 175, 80, 0.2)';
                    target.style.transition = 'background-color 0.5s';
                    target.style.padding = '10px';
                    target.style.borderRadius = '5px';
                    
                    setTimeout(() => {{
                        target.style.backgroundColor = '';
                        target.style.padding = '';
                    }}, 2500);
                    
                    return true;
                }} else {{
                    console.log('Chat history section not found yet, will retry...');
                    return false;
                }}
            }}
            
            // Try immediately
            if (!scrollToSummary_{scroll_counter}()) {{
                // Retry with multiple delays to account for content loading
                // Delays: 500ms, 1s, 2s, 3s (to handle slow LLM responses)
                setTimeout(scrollToSummary_{scroll_counter}, 500);
                setTimeout(scrollToSummary_{scroll_counter}, 1000);
                setTimeout(scrollToSummary_{scroll_counter}, 2000);
                setTimeout(scrollToSummary_{scroll_counter}, 3000);
            }}
        </script>
        """
        # Use components.html() WITHOUT key parameter - uniqueness is in function name
        # This is the working approach from scroll_to_single_doc_chat
        components.html(scroll_script, height=0)
        
        # Don't reset to False, just keep counter (allows multiple triggers)
        # Counter will be reset on Clear Context or new search
        
        # Handle scrolling to new follow-up answer
        if st.session_state.get('scroll_to_new_answer', False):
            scroll_to_element("chat-history-section")
            st.session_state.scroll_to_new_answer = False
        
        # Handle scrolling to results section after search
        if st.session_state.get('scroll_to_results', False):
            scroll_to_element("search-results-section")
            st.session_state.scroll_to_results = False
    
    # Handle scrolling to single-doc chat section - SAME APPROACH AS SUMMARY SCROLL
    # CRITICAL: This must be OUTSIDE the chat_history block so it works even without existing chat history
    if st.session_state.get('scroll_to_single_doc_chat', False):
        # METHOD 1: Use components.html() with iframe-based script (same as summary scroll)
        scroll_script_iframe = """
        <script>
            // Access parent window from iframe
            const parentWindow = window.parent;
            const parentDocument = parentWindow.document;
            
            function scrollToSingleDocChat() {
                console.log('Attempting to scroll to single-doc chat section...');
                
                // Try multiple ways to find the target
                let target = parentDocument.getElementById('single-doc-chat-section');
                
                if (!target) {
                    // Try finding by text content - look for "Ask About:" 
                    const allElements = parentDocument.querySelectorAll('summary, details, [data-testid="stExpander"]');
                    for (let elem of allElements) {
                        if (elem.textContent && elem.textContent.includes('Ask About:')) {
                            target = elem.closest('[data-testid="stExpander"]') || elem;
                            console.log('Found target via text search');
                            break;
                        }
                    }
                }
                
                if (!target) {
                    // Last resort: find last visible expander
                    const expanders = parentDocument.querySelectorAll('[data-testid="stExpander"]');
                    if (expanders.length > 0) {
                        for (let i = expanders.length - 1; i >= 0; i--) {
                            if (expanders[i].offsetHeight > 0) {
                                target = expanders[i];
                                console.log('Using last visible expander');
                                break;
                            }
                        }
                    }
                }
                
                if (target) {
                    console.log('Found single-doc chat target, scrolling...');
                    target.scrollIntoView({behavior: 'smooth', block: 'start'});
                    
                    // Add highlight effect
                    target.style.backgroundColor = 'rgba(33, 150, 243, 0.2)';
                    target.style.transition = 'background-color 0.5s';
                    target.style.padding = '10px';
                    target.style.borderRadius = '5px';
                    
                    setTimeout(() => {
                        target.style.backgroundColor = '';
                        target.style.padding = '';
                    }, 2500);
                } else {
                    console.log('Single-doc chat section not found, scrolling to bottom');
                    parentWindow.scrollTo({
                        top: parentDocument.body.scrollHeight - parentWindow.innerHeight,
                        behavior: 'smooth'
                    });
                }
            }
            
            // Try multiple times with different delays
            setTimeout(scrollToSingleDocChat, 800);
            setTimeout(scrollToSingleDocChat, 2000);
        </script>
        """
        components.html(scroll_script_iframe, height=0)
        
        # Add a visual indicator to help users find the chat section
        st.info("⬇️ You can now ask questions in the **Ask About** section below")
        
        # METHOD 2: Add simpler fallback using HTML (same as summary scroll)
        st.markdown(
            """
            <script>
            function simpleSingleDocScroll() {
                // Find "Ask About:" expander
                let target = null;
                const summaries = document.querySelectorAll('summary');
                for (let s of summaries) {
                    if (s.textContent.includes('Ask About:')) {
                        target = s.closest('[data-testid="stExpander"]') || s;
                        break;
                    }
                }
                if (!target) {
                    // Try expanders
                    const expanders = document.querySelectorAll('[data-testid="stExpander"]');
                    if (expanders.length > 0) target = expanders[expanders.length - 1];
                }
                if (target) {
                    target.scrollIntoView({behavior: 'smooth'});
                    target.style.backgroundColor = 'rgba(33, 150, 243, 0.2)';
                    setTimeout(() => target.style.backgroundColor = '', 2000);
                }
            }
            setTimeout(simpleSingleDocScroll, 1000);
            </script>
            """, 
            unsafe_allow_html=True
        )
        
        st.session_state.scroll_to_single_doc_chat = False
    
    # Single-Document Chat Interface (Collapsible)
    if st.session_state.get('single_doc_chat_active', False) and st.session_state.single_doc_context:
        st.markdown("---")
        st.markdown('<div id="single-doc-chat-section" class="scroll-anchor"></div>', unsafe_allow_html=True)
        
        doc = st.session_state.single_doc_context
        doc_idx = st.session_state.single_doc_index
        
        # Collapsible expander for Single Document Chat - expand only if this is the active section
        is_active = st.session_state.active_section == f'single_doc_{doc_idx}'
        with st.expander(f"💬 Ask About: {doc.get('title', 'Document')} (Document #{doc_idx})", expanded=is_active):
            st.info(f"📄 **Document {doc_idx}** | Space: {doc.get('space', 'Unknown')} | Using full document context (up to 7500 chars)")
            
            # Single document Q&A form
            with st.form(key=f"single_doc_qa_form_{doc_idx}", clear_on_submit=True):
                single_question = st.text_area(
                    "Your question about this document:",
                    placeholder="e.g., What are the main steps described here?\n\nPress Ctrl+Enter to submit",
                    height=100,
                    key=f"single_doc_question_input_{doc_idx}"
                )
                
                col1, col2 = st.columns([1, 4])
                with col1:
                    submit = st.form_submit_button("💬 Ask", use_container_width=True)
                with col2:
                    close_chat = st.form_submit_button("❌ Close", use_container_width=True)
                
                if close_chat:
                    st.session_state.single_doc_chat_active = False
                    st.session_state.single_doc_context = None
                    st.session_state.single_doc_index = None
                    st.rerun()
                
                if submit and single_question:
                    with st.spinner("Getting answer for this document..."):
                        # Pass document ID to backend so it can fetch full content
                        # Backend will fetch full content on-demand (same as summarization)
                        # This ensures consistent behavior between summarize and Q&A
                        result = ask_followup_question_for_doc(single_question, doc)
                        
                        if result.get('answer'):
                            # Add to chat history with source links
                            st.session_state.chat_history.append({
                                'type': 'single_doc_qa',
                                'doc_title': doc.get('title', 'Document'),
                                'doc_index': doc_idx,
                                'question': single_question,
                                'answer': result['answer'],
                                'source_links': result.get('source_links', []),  # Include source links
                                'timestamp': 'now'
                            })
                            # Set this single doc as active section
                            st.session_state.active_section = f'single_doc_{doc_idx}'
                            st.session_state.scroll_to_new_answer = True
                            st.rerun()
            
            # Display Q&A history for this document
            single_doc_qa = [item for item in st.session_state.chat_history 
                             if item.get('type') == 'single_doc_qa' and item.get('doc_index') == doc_idx]
            
            if single_doc_qa:
                st.markdown("**Q&A History for this document:**")
                for item in single_doc_qa:
                    with st.container():
                        st.markdown(
                            f"""
                            <div style="background: #e3f2fd; padding: 10px; border-radius: 10px; margin: 5px 0;">
                                <strong>Q:</strong> {item['question']}
                            </div>
                            <div style="background: #f3e5f5; padding: 10px; border-radius: 10px; margin: 5px 0 15px 0;">
                                <strong>A:</strong> {item['answer']}
                            </div>
                            """, 
                            unsafe_allow_html=True
                        )
                        
                        # Show source link if available (for fallback scenarios)
                        if 'source_links' in item and item['source_links']:
                            for link in item['source_links']:
                                st.markdown(
                                    f"""
                                    <div style="margin: 5px 0; padding: 8px; background-color: #fafafa; border-radius: 5px; border-left: 3px solid #4caf50;">
                                        <a href="{link['url']}" target="_blank" style="text-decoration: none; color: #1976d2;">
                                            📄 <strong>Source: {link['title']}</strong> (Space: {link.get('space', 'Unknown')})
                                        </a>
                                    </div>
                                    """, 
                                    unsafe_allow_html=True
                                )
    
    # Follow-up Chat Interface (Collapsible)
    if st.session_state.get('show_followup_chat', False) and st.session_state.search_results:
        st.markdown("---")
        
        # Create enhanced anchor for scrolling to chat
        st.markdown('<div id="followup-chat-section" class="scroll-anchor"></div>', unsafe_allow_html=True)
        
        # Count follow-up Q&As
        followup_count = sum(1 for item in st.session_state.chat_history if item.get('type') == 'followup')
        
        # Collapsible expander for Follow-up Chat - expand only if this is the active section
        is_active = st.session_state.active_section == 'multi_doc_chat'
        with st.expander(f"💬 Follow-up Chat (Multi-Document Q&A) - {followup_count} Q&As", expanded=is_active):
            
            # Handle scrolling to chat when first opened
            if st.session_state.get('scroll_to_chat', False):
                    # Use parent window access approach
                    scroll_script = f"""
            <script>
                // Access parent window from iframe
                const parentWindow = window.parent;
                const parentDocument = parentWindow.document;
                
                function scrollToChat() {{
                    console.log('Attempting to scroll to follow-up chat section...');
                    
                    // Try multiple ways to find the target
                    let target = parentDocument.getElementById('followup-chat-section') ||
                                parentDocument.querySelector('form[data-testid="stForm"]') ||
                                parentDocument.querySelector('h3[data-testid*="follow"]');
                    
                    if (!target) {{
                        // Try finding by text content
                        const headings = parentDocument.querySelectorAll('h3');
                        for (let h of headings) {{
                            if (h.textContent.includes('Follow-up Chat')) {{
                                target = h;
                                break;
                            }}
                        }}
                    }}
                    
                    if (!target) {{
                        // Try to find the form at the bottom
                        const forms = parentDocument.querySelectorAll('form');
                        if (forms.length > 0) {{
                            target = forms[forms.length - 1]; // Get the last form
                        }}
                    }}
                    
                    if (target) {{
                        console.log('Found follow-up chat target, scrolling...');
                        
                        // Scroll to the target
                        target.scrollIntoView({{
                            behavior: 'smooth',
                            block: 'start'
                        }});
                        
                        // Add highlight effect
                        target.style.backgroundColor = 'rgba(76, 175, 80, 0.2)';
                        target.style.transition = 'background-color 0.5s';
                        target.style.padding = '10px';
                        target.style.borderRadius = '5px';
                        
                        setTimeout(() => {{
                            target.style.backgroundColor = '';
                            target.style.padding = '';
                        }}, 2500);
                    }} else {{
                        console.log('Follow-up chat section not found, scrolling to bottom');
                        parentWindow.scrollTo({{
                            top: parentDocument.body.scrollHeight - parentWindow.innerHeight,
                            behavior: 'smooth'
                        }});
                    }}
                }}
                
                // Try multiple times with different delays
                setTimeout(scrollToChat, 800);
                setTimeout(scrollToChat, 2000);
            </script>
                    """
                    components.html(scroll_script, height=0)
                    
                    # Add a visual indicator to help users find the chat section
                    st.info("⬇️ You can now ask follow-up questions in the **chat form** below")
                    
                    # Try a simpler approach using HTML
                    st.markdown(
                        """
                <script>
                function simpleChatScroll() {
                    // Find Follow-up Chat heading or form
                    let target = null;
                    const headings = document.querySelectorAll('h3');
                    for (let h of headings) {
                        if (h.textContent.includes('Follow-up Chat')) {
                            target = h;
                            break;
                        }
                    }
                    if (!target) {
                        const forms = document.querySelectorAll('form');
                        if (forms.length > 0) target = forms[forms.length - 1];
                    }
                    if (target) {
                        target.scrollIntoView({behavior: 'smooth'});
                        target.style.backgroundColor = 'rgba(76, 175, 80, 0.2)';
                        setTimeout(() => target.style.backgroundColor = '', 2000);
                    }
                }
                setTimeout(simpleChatScroll, 1000);
                        </script>
                        """, 
                        unsafe_allow_html=True
                    )
                    
                    st.session_state.scroll_to_chat = False
            
            # Enhanced Chat Interface with immediate responses
            st.markdown(
                """
                <div style="background: linear-gradient(90deg, #e3f2fd, #f3e5f5); padding: 15px; border-radius: 10px; margin: 10px 0;">
                    <h4 style="margin: 0; color: #1976d2;">💬 Interactive Chat Interface</h4>
                    <p style="margin: 5px 0 0 0; color: #666; font-size: 0.9em;">Ask follow-up questions and get instant answers with source links</p>
                </div>
                """, 
                unsafe_allow_html=True
            )
            
            # Chat conversation area - display as chat bubbles
            chat_container = st.container()
            with chat_container:
                followup_history = [item for item in st.session_state.chat_history if item['type'] == 'followup']
                
                if followup_history:
                    st.markdown("**Conversation History:**")
                    for i, item in enumerate(followup_history):
                        # Question (user bubble)
                        st.markdown(
                            f"""
                            <div style="background: linear-gradient(135deg, #e3f2fd, #bbdefb); padding: 12px; border-radius: 15px; margin: 8px 0; margin-left: 40px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                                <strong style="color: #1976d2;">🙋 You:</strong> {item['question']}
                            </div>
                            """, 
                            unsafe_allow_html=True
                        )
                        
                        # Answer (assistant bubble)
                        st.markdown(
                            f"""
                            <div style="background: linear-gradient(135deg, #f3e5f5, #e1bee7); padding: 12px; border-radius: 15px; margin: 8px 0; margin-right: 40px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                                <strong style="color: #7b1fa2;">🤖 Assistant:</strong> {item['answer']}
                            </div>
                            """, 
                            unsafe_allow_html=True
                        )
                        
                        # Show source links if available
                        if 'source_links' in item and item['source_links']:
                            st.markdown(
                                """
                                <div style="background: linear-gradient(135deg, #f5f5f5, #eeeeee); padding: 10px; border-radius: 10px; margin: 5px 0; margin-right: 40px; border-left: 4px solid #2196f3;">
                                    <strong style="color: #1976d2;">📚 Related Sources:</strong>
                                </div>
                                """, 
                                unsafe_allow_html=True
                            )
                            
                            # Display source links with better formatting
                            for idx, link in enumerate(item['source_links'][:3]):
                                st.markdown(
                                    f"""
                                    <div style="margin: 5px 40px 5px 50px; padding: 8px; background-color: #fafafa; border-radius: 5px; border-left: 3px solid #4caf50;">
                                        <a href="{link['url']}" target="_blank" style="text-decoration: none; color: #1976d2;">
                                            📄 <strong>{link['title']}</strong>
                                        </a>
                                    </div>
                                    """, 
                                    unsafe_allow_html=True
                                )
                        
                        if i < len(followup_history) - 1:
                            st.markdown("---")
            
            # Initialize session state for immediate response display
            if 'processing_question' not in st.session_state:
                st.session_state.processing_question = False
            if 'current_processing_question' not in st.session_state:
                st.session_state.current_processing_question = ""
            
            # Show processing state if active
            if st.session_state.processing_question:
                st.markdown(
                    f"""
                    <div style="background: linear-gradient(135deg, #e3f2fd, #bbdefb); padding: 12px; border-radius: 15px; margin: 8px 0; margin-left: 40px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                        <strong style="color: #1976d2;">🙋 You:</strong> {st.session_state.current_processing_question}
                    </div>
                    """, 
                    unsafe_allow_html=True
                )
                
                st.markdown(
                    """
                    <div style="background: linear-gradient(135deg, #fff3e0, #ffcc80); padding: 12px; border-radius: 15px; margin: 8px 0; margin-right: 40px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); animation: pulse 1.5s ease-in-out infinite alternate;">
                        <strong style="color: #f57c00;">🤖 Assistant:</strong> <em>Analyzing your question... 🤔</em>
                    </div>
                    <style>
                    @keyframes pulse {
                        from { opacity: 0.8; }
                        to { opacity: 1; }
                    }
                    </style>
                    """, 
                    unsafe_allow_html=True
                )
            
            # Enhanced Chat input form
            st.markdown(
                """
                <div style="background: linear-gradient(90deg, #f8f9fa, #e9ecef); padding: 15px; border-radius: 10px; margin: 15px 0; border: 2px solid #dee2e6;">
                    <h5 style="margin: 0 0 10px 0; color: #495057;">💭 Ask Your Follow-up Question</h5>
                </div>
                """, 
                unsafe_allow_html=True
            )
            
            with st.form("followup_form", clear_on_submit=True):
                followup_query = st.text_area(
                    "Your question:", 
                    placeholder="e.g., How does this relate to security policies? What are the implementation steps?\n\nPress Ctrl+Enter to submit",
                    height=100,
                    key="followup_input_form",
                    help="Type your question and press Ctrl+Enter (or click Send) to get an instant answer with relevant source links"
                )
                
                col_send, col_close = st.columns(2)
                with col_send:
                    send_button = st.form_submit_button("📨 Send", help="Send Message", use_container_width=True, type="primary")
                with col_close:
                    close_button = st.form_submit_button("❌ Close", help="Close Chat", use_container_width=True)
                
                # Handle form submissions
                if send_button and followup_query.strip():
                    # Set processing state to show immediate feedback
                    st.session_state.processing_question = True
                    st.session_state.current_processing_question = followup_query.strip()
                    st.rerun()
                
                if close_button:
                    st.session_state.show_followup_chat = False
                    st.session_state.processing_question = False
                    st.session_state.current_processing_question = ""
                    st.rerun()
            
            # Process the question if we're in processing state
            if st.session_state.processing_question and st.session_state.current_processing_question:
                with st.spinner("🔍 Searching for answer..."):
                    # For multi-doc follow-up, DON'T send context - let backend fetch full content
                    # from conversation_context['documents'] with proper full content fetch
                    followup_result = ask_followup_question(st.session_state.current_processing_question, None)
                    if followup_result.get('answer'):
                        # Add to chat history with source links
                        chat_item = {
                            'type': 'followup',
                            'question': st.session_state.current_processing_question,
                            'answer': followup_result['answer'],
                            'timestamp': 'now'
                        }
                        
                        # Add source links if available
                        if followup_result.get('source_links'):
                            chat_item['source_links'] = followup_result['source_links']
                        
                        st.session_state.chat_history.append(chat_item)
                        
                        # Keep multi-doc chat as active section
                        st.session_state.active_section = 'multi_doc_chat'
                        
                        # Reset processing state
                        st.session_state.processing_question = False
                        st.session_state.current_processing_question = ""
                        st.rerun()
            
            # Auto-scroll to bottom instruction
            if followup_history:
                st.info("💡 **Tip:** New answers appear above. Use the chat input below to continue the conversation.")
    
    # Sidebar info
    with st.sidebar:
        st.header("ℹ️ Information")
        
        # Space loading status with user-focused information
        if st.session_state.available_spaces:
            total_spaces = len(st.session_state.available_spaces)
            metadata = st.session_state.get('spaces_metadata', {})
            
            if st.session_state.get('spaces_loading_complete', False):
                if metadata.get('user_focused', False):
                    st.success(f"✅ {total_spaces} user-focused spaces loaded")
                    st.caption("🎯 Prioritized by your recent activity")
                else:
                    st.success(f"✅ {total_spaces} spaces loaded (complete)")
            else:
                if metadata.get('user_focused', False):
                    st.info(f"🎯 {total_spaces} user-focused spaces available")
                    st.caption("Spaces you've recently accessed")
                else:
                    st.info(f"🔄 {total_spaces} spaces available")
                
                # Show loading progress
                import time
                last_load = st.session_state.get('last_batch_load_time', 0)
                if last_load > 0:
                    time_since = int(time.time() - last_load)
                    if time_since < 5:
                        st.caption(f"Next batch in {5-time_since}s...")
                    else:
                        st.caption("Loading next batch...")
        else:
            st.warning("⚠️ No spaces loaded")
        
        if st.session_state.chat_history:
            st.info(f"💬 {len(st.session_state.chat_history)} chat items")
        
        st.markdown("---")
        st.markdown("**How to use:**")
        st.markdown("1. **Search:** Enter your question and optionally select a space")
        st.markdown("2. **Review:** Check the AI-generated answer and source documents")
        st.markdown("3. **Summarize:** Get a concise summary of all retrieved documents")
        st.markdown("4. **Follow-up:** Ask related questions based on the current context")
        st.markdown("5. **New Search:** Automatically clears previous context for fresh start")
        st.markdown("6. **Clear:** Manually clear chat history anytime")
        
        st.markdown("---")
        st.markdown("**Features:**")
        st.markdown("- 🔍 **Intelligent Search** across Confluence spaces")
        st.markdown("- 🎯 **User-Focused Spaces** - prioritizes your recently accessed spaces")
        st.markdown("- 📄 **Document Summarization** for quick insights")
        st.markdown("- ❓ **Follow-up Questions** with context awareness")
        st.markdown("- 💬 **Chat History** to track your conversation")
        st.markdown("- 🔄 **Auto-Clear Context** on new searches")
        st.markdown("- 🗑️ **Manual Clear** to reset anytime")
        
        st.markdown("---")
        st.markdown("**About User-Focused Spaces:**")
        st.caption("🎯 The app prioritizes spaces where you've recently:")
        st.caption("• Viewed or accessed content")
        st.caption("• Created or modified pages")  
        st.caption("• Had recent activity")
        st.caption("This shows up to 200 most relevant spaces first!")

if __name__ == "__main__":
    main()
