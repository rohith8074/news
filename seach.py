#!/usr/bin/env python3
"""
Simple Production News Search API

Two main functions:
1. get_queries() - Generate search queries from user input
2. search_news() - Execute queries and get results

Usage:
    from production_news_search import get_queries, search_news
    
    # Step 1: Generate queries
    queries = get_queries(
        companies=["Google", "Anthropic"],
        topics=["AI"],
        areas=["Gemini 3", "Profits"]
    )
    
    # Step 2: Execute search
    results = search_news(
        companies=["Google", "Anthropic"],
        areas=["Gemini 3", "Profits"],
        group_by_query=True
    )
"""

import os
import json
import time
import random
from typing import List, Dict, Any, Optional, Union
from urllib.parse import urlparse
import requests

# ==================== CONFIGURATION ====================

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
GOOGLE_CX = os.getenv("GOOGLE_CX", "")
CSE_URL = "https://www.googleapis.com/customsearch/v1"

# Trusted news domains
PRIORITY_NEWS_DOMAINS = {
    "techcrunch.com", "reuters.com", "bloomberg.com", "theverge.com",
    "venturebeat.com", "wired.com", "arstechnica.com", "wsj.com",
    "ft.com", "cnbc.com", "businessinsider.com", "axios.com",
}

# Exclude low-quality sources
EXCLUDED_DOMAINS = {
    "reddit.com", "quora.com", "youtube.com", "facebook.com",
    "twitter.com", "linkedin.com", "medium.com", "stackoverflow.com",
}

# News URL patterns
NEWS_URL_PATTERNS = ["/news/", "/article/", "/press-release/", "/story/", "/202"]

# Spam signals
SPAM_SIGNALS = ["sponsored", "advertisement", "promotional", "buy now", "limited offer"]

# Default settings
DEFAULT_DATE_WINDOW = "m1"
DEFAULT_MAX_QUERIES = 30
DEFAULT_RESULTS_PER_QUERY = 10
MIN_RELEVANCE_SCORE = 4
CSE_TIMEOUT = 15
CSE_RETRIES = 2

# ==================== UTILITIES ====================

def _to_list(value: Union[str, List[str], None]) -> List[str]:
    """Convert input to list of strings."""
    if value is None:
        return []
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return []
        if "," in value:
            return [s.strip() for s in value.split(",") if s.strip()]
        return [value]
    return [str(v).strip() for v in value if str(v).strip()]

def _clean_text(text: str, max_len: int = 100) -> str:
    """Clean and truncate text."""
    import re
    text = str(text).strip()
    text = text.replace('"', '').replace("'", "")
    text = text.replace("site:", "").replace("intitle:", "").replace("inurl:", "")
    text = re.sub(r'[^\w\s\-&.]', ' ', text)
    text = " ".join(text.split())
    if len(text) > max_len:
        text = text[:max_len].rsplit(' ', 1)[0]
    return text

def _extract_domain(url: str) -> str:
    """Extract clean domain from URL."""
    try:
        domain = urlparse(url).netloc.lower()
        return domain[4:] if domain.startswith("www.") else domain
    except:
        return ""

def _sleep_backoff(attempt: int):
    """Exponential backoff."""
    time.sleep(random.uniform(0, min(2 ** attempt, 5.0)))

# ==================== MAIN FUNCTION 1: GENERATE QUERIES ====================

def get_queries(
    companies: Union[str, List[str], None] = None,
    topics: Union[str, List[str], None] = None,
    areas: Union[str, List[str], None] = None,
    max_queries: int = DEFAULT_MAX_QUERIES
) -> List[str]:
    """
    🎯 GENERATE SEARCH QUERIES FROM USER INPUT
    
    Takes user's selected companies, topics, and areas.
    Returns a list of optimized Google Custom Search queries.
    
    Args:
        companies: Company names - string "Google,Anthropic" or list ["Google", "Anthropic"]
        topics: Topic keywords - optional context for search
        areas: Focus areas - "Gemini 3,Profits" or ["Gemini 3", "Profits"]
        max_queries: Maximum queries to generate (default: 30)
    
    Returns:
        List of query strings ready to use with Google CSE
    
    Examples:
        # Search everywhere (excludes social media/forums only)
        queries = get_queries(
            companies=["Google", "Anthropic"],
            areas=["Gemini 3", "Profits"]
        )
        
        # String input (comma-separated)
        queries = get_queries(
            companies="Microsoft,Amazon",
            areas="new CEO,quarterly earnings"
        )
    """
    # Validate and clean inputs
    companies_list = [_clean_text(c) for c in _to_list(companies)][:20]
    topics_list = [_clean_text(t) for t in _to_list(topics)][:20]
    areas_list = [_clean_text(a) for a in _to_list(areas)][:20]
    
    companies_list = [c for c in companies_list if c]
    topics_list = [t for t in topics_list if t]
    areas_list = [a for a in areas_list if a]
    
    # Auto-merge topics into areas if no areas
    if not areas_list and topics_list:
        areas_list = topics_list
        topics_list = []
    
    # Fallback for empty inputs
    if not (companies_list or areas_list):
        areas_list = ["technology news", "startup news"]
    
    queries = []
    seen = set()
    
    # Exclude noisy domains (social media, forums, etc.)
    exclude = " ".join(f"-site:{s}" for s in list(EXCLUDED_DOMAINS)[:5])
    
    # Strategy 1: Company + Area
    if companies_list and areas_list:
        limit = min(len(companies_list) * len(areas_list), max_queries // 2)
        count = 0
        for company in companies_list:
            for area in areas_list:
                if count >= limit:
                    break
                q = f'"{company}" "{area}" (news OR announced OR launches) {exclude}'
                q = " ".join(q.split())[:500]
                if q not in seen:
                    seen.add(q)
                    queries.append(q)
                    count += 1
            if count >= limit:
                break
    
    # Strategy 2: Company only
    if companies_list and len(queries) < max_queries:
        for company in companies_list[:10]:
            q = f'"{company}" (news OR update OR announcement) {exclude}'
            q = " ".join(q.split())[:500]
            if q not in seen:
                seen.add(q)
                queries.append(q)
    
    # Strategy 3: Area only
    if areas_list and len(queries) < max_queries:
        for area in areas_list[:10]:
            q = f'"{area}" news {exclude}'
            q = " ".join(q.split())[:500]
            if q not in seen:
                seen.add(q)
                queries.append(q)
    
    return queries[:max_queries]

# ==================== API CALLS ====================

def call_search_api(
    query: str,
    num_results: int = DEFAULT_RESULTS_PER_QUERY,
    date_restrict: str = DEFAULT_DATE_WINDOW
) -> List[Dict[str, Any]]:
    """Call Google Custom Search API with retry logic."""
    if not GOOGLE_API_KEY or not GOOGLE_CX:
        raise RuntimeError(
            "Google API credentials not configured. Set environment variables:\n"
            "  export GOOGLE_API_KEY='your_key'\n"
            "  export GOOGLE_CX='your_cx_id'"
        )
    
    params = {
        "key": GOOGLE_API_KEY,
        "cx": GOOGLE_CX,
        "q": query,
        "num": min(num_results, 10),
        "sort": "date",
    }
    if date_restrict:
        params["dateRestrict"] = date_restrict
    
    for attempt in range(CSE_RETRIES + 1):
        try:
            resp = requests.get(CSE_URL, params=params, timeout=CSE_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            
            if "error" in data:
                raise RuntimeError(f"API Error: {data['error'].get('message', 'Unknown')}")
            
            return data.get("items", [])
            
        except requests.RequestException as e:
            if attempt < CSE_RETRIES:
                _sleep_backoff(attempt)
            else:
                raise RuntimeError(f"API call failed: {str(e)}")
    
    return []

# ==================== RELEVANCE SCORING ====================

def score_article(article: Dict[str, Any], context: Dict[str, Any]) -> int:
    """
    Score article relevance (0-10) based on content quality indicators.
    No domain-based scoring - all domains treated equally.
    """
    title = (article.get("title") or "").lower()
    snippet = (article.get("snippet") or "").lower()
    link = article.get("link", "")
    domain = _extract_domain(link)
    
    # Spam check
    for signal in SPAM_SIGNALS:
        if signal in snippet or signal in title:
            return 0
    
    # Excluded domain check
    if domain in EXCLUDED_DOMAINS:
        return 0
    
    score = 0
    
    # URL pattern (news-like URLs)
    if any(pattern in link.lower() for pattern in NEWS_URL_PATTERNS):
        score += 2
    
    # Title relevance (strong signal)
    company = context.get("company", "")
    area = context.get("area", "")
    if company and company.lower() in title:
        score += 3
    elif area and area.lower() in title:
        score += 2
    
    # Snippet relevance (keyword matches)
    keywords = [company, area] + context.get("topics", [])
    matches = sum(1 for kw in keywords if kw and kw.lower() in snippet)
    score += min(matches * 2, 4)  # Up to 4 points for keyword matches
    
    # Recency signals
    recent = ["today", "yesterday", "announced", "launches", "releases", "breaking"]
    if any(term in snippet for term in recent):
        score += 1
    
    return score

def filter_relevant(
    articles: List[Dict[str, Any]],
    context: Dict[str, Any],
    min_score: int = MIN_RELEVANCE_SCORE
) -> List[Dict[str, Any]]:
    """Filter articles by relevance score."""
    scored = []
    for article in articles:
        score = score_article(article, context)
        if score >= min_score:
            article["relevance_score"] = score
            scored.append(article)
    return sorted(scored, key=lambda x: x["relevance_score"], reverse=True)

# ==================== MAIN FUNCTION 2: EXECUTE SEARCH ====================

def search_news(
    companies: Union[str, List[str], None] = None,
    topics: Union[str, List[str], None] = None,
    areas: Union[str, List[str], None] = None,
    date_window: str = DEFAULT_DATE_WINDOW,
    max_queries: int = DEFAULT_MAX_QUERIES,
    group_by_query: bool = False
) -> Dict[str, Any]:
    """
    🎯 EXECUTE SEARCH AND GET RESULTS
    
    Takes user input, generates queries, calls Google CSE, and returns results.
    Searches all news sources on the web (excludes social media and forums).
    
    Args:
        companies: Company names
        topics: Topic keywords (optional)
        areas: Focus areas
        date_window: Time window - "d1" (day), "d7" (week), "m1" (month), "m3", "y1" (year)
        max_queries: Max queries to generate
        group_by_query: Return results grouped by each query (default: False)
    
    Returns:
        If group_by_query=False:
        {
            "articles": [...],
            "total_articles": 45,
            "unique_sources": 12,
            "queries_used": ["query1", "query2"]
        }
        
        If group_by_query=True:
        {
            "results_by_query": {
                "query string": {
                    "articles": [...],
                    "total": 10,
                    "relevant": 5,
                    "avg_score": 6.8,
                    "status": "success"
                }
            },
            "all_articles": [...],
            "total_articles": 45
        }
    
    Examples:
        # Get all articles together
        results = search_news(
            companies=["Google", "Anthropic"],
            areas=["Gemini 3", "Profits"]
        )
        
        # Get results grouped by each query
        results = search_news(
            companies="Microsoft,Amazon",
            areas="new CEO,quarterly earnings",
            group_by_query=True
        )
    """
    # Convert inputs to lists
    companies_list = _to_list(companies)
    topics_list = _to_list(topics)
    areas_list = _to_list(areas)
    
    # Generate queries internally
    query_strings = get_queries(companies_list, topics_list, areas_list, max_queries)
    
    # Build query info for context
    query_infos = []
    companies_clean = [_clean_text(c) for c in companies_list if c]
    areas_clean = [_clean_text(a) for a in areas_list if a]
    
    for q in query_strings:
        # Try to extract company and area from query
        company = None
        area = None
        for c in companies_clean:
            if c.lower() in q.lower():
                company = c
                break
        for a in areas_clean:
            if a.lower() in q.lower():
                area = a
                break
        
        query_infos.append({
            "query": q,
            "company": company,
            "area": area
        })
    
    # Execute queries
    all_articles = []
    queries_used = []
    results_by_query = {}
    
    context = {
        "companies": companies_clean,
        "topics": topics_list,
        "areas": areas_clean
    }
    
    for query_info in query_infos:
        query_str = query_info["query"]
        
        try:
            # Call API
            raw_results = call_search_api(query_str, date_restrict=date_window)
            
            if not raw_results:
                if group_by_query:
                    results_by_query[query_str] = {
                        "articles": [],
                        "total": 0,
                        "relevant": 0,
                        "avg_score": 0,
                        "status": "no_results"
                    }
                continue
            
            # Score and filter
            query_context = {
                "company": query_info.get("company"),
                "area": query_info.get("area"),
                "topics": topics_list
            }
            
            relevant_articles = filter_relevant(raw_results, query_context)
            
            # Add metadata
            for article in relevant_articles:
                article["company"] = query_info.get("company")
                article["area"] = query_info.get("area")
                article["source"] = _extract_domain(article.get("link", ""))
            
            if relevant_articles or group_by_query:
                queries_used.append(query_str)
                
                if group_by_query:
                    avg_score = sum(a.get("relevance_score", 0) for a in relevant_articles) / len(relevant_articles) if relevant_articles else 0
                    results_by_query[query_str] = {
                        "articles": relevant_articles,
                        "total": len(raw_results),
                        "relevant": len(relevant_articles),
                        "avg_score": round(avg_score, 2),
                        "status": "success" if relevant_articles else "low_relevance"
                    }
                
                all_articles.extend(relevant_articles)
        
        except Exception as e:
            if group_by_query:
                results_by_query[query_str] = {
                    "articles": [],
                    "total": 0,
                    "relevant": 0,
                    "avg_score": 0,
                    "status": "error",
                    "error": str(e)
                }
    
    # Deduplicate by URL
    seen_urls = set()
    unique_articles = []
    for article in all_articles:
        url = article.get("link")
        if url and url not in seen_urls:
            seen_urls.add(url)
            unique_articles.append(article)
    
    # Sort by relevance
    unique_articles.sort(key=lambda x: x.get("relevance_score", 0), reverse=True)
    
    # Get unique sources
    unique_sources = set(a.get("source", "") for a in unique_articles if a.get("source"))
    
    # Build response
    response = {
        "total_articles": len(unique_articles),
        "unique_sources": len(unique_sources),
        "queries_used": queries_used,
    }
    
    if group_by_query:
        response["results_by_query"] = results_by_query
        response["all_articles"] = unique_articles
    else:
        response["articles"] = unique_articles
    
    return response

# ==================== EXPORTS ====================

#__all__ = ["get_queries", "search_news"]